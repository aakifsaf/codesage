"""
The core AI auditor that uses LLM (Ollama) to analyze code with RAG context.
"""
import logging
import json
from typing import List, Dict, Any, Optional
from pathlib import Path

from langchain_ollama import OllamaLLM
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.documents import Document
from langchain_core.output_parsers import BaseOutputParser
from langchain_classic.chains import LLMChain
from langchain_core.callbacks import BaseCallbackHandler

from .config import settings
from .vector_store import get_vector_store

logger = logging.getLogger(__name__)


class AuditIssueParser(BaseOutputParser):
    """
    Custom parser for extracting structured audit issues from LLM response.
    """
    
    def parse(self, text: str) -> List[Dict[str, Any]]:
        """
        Parse LLM response into structured audit issues.
        Expected format is JSON list of issue objects.
        """
        try:
            # Try to find JSON array in the response
            lines = text.strip().split('\n')
            json_start = -1
            json_end = -1
            
            for i, line in enumerate(lines):
                if line.strip().startswith('['):
                    json_start = i
                if line.strip().endswith(']'):
                    json_end = i
                    break
            
            if json_start != -1 and json_end != -1:
                json_str = '\n'.join(lines[json_start:json_end + 1])
                issues = json.loads(json_str)
            else:
                # Try to parse the entire response as JSON
                issues = json.loads(text.strip())
            
            # Validate issues structure
            if not isinstance(issues, list):
                issues = [issues]
            
            validated_issues = []
            for issue in issues:
                if isinstance(issue, dict):
                    validated_issues.append(issue)
            
            return validated_issues
            
        except json.JSONDecodeError as e:
            logger.warning(f"Failed to parse LLM response as JSON: {e}\nResponse: {text[:500]}...")
            # Fallback: return a generic issue with the raw text
            return [{
                "title": "Analysis Output (Unparsed)",
                "severity": "info",
                "category": "misc",
                "description": text[:1000],
                "file": "unknown",
                "line": 0,
                "confidence": 0.5,
                "recommendation": "The LLM response could not be parsed. Review manually."
            }]
    
    @property
    def _type(self) -> str:
        return "audit_issue_parser"


class CodeAuditor:
    """
    Main auditor class that performs semantic code analysis using LLM with RAG.
    """
    
    def __init__(self, project_name: Optional[str] = None):
        """
        Initialize the auditor with LLM and vector store.
        
        Args:
            project_name: Name of the project to audit
        """
        self.project_name = project_name or "default_project"
        
        # Initialize Ollama LLM
        logger.info(f"Initializing Ollama LLM with model: {settings.llm_model}")
        self.llm = OllamaLLM(
            model=settings.llm_model,
            base_url=settings.llm_base_url,
            temperature=settings.llm_temperature,
            callback_manager=None  # We'll add streaming callbacks later if needed
        )
        
        # Get vector store for the project
        self.vector_store = get_vector_store(self.project_name)
        
        # Define audit categories and their prompts
        self.audit_categories = {
            "security": {
                "name": "Security Vulnerabilities",
                "description": "Detect security issues like injections, auth flaws, etc.",
                "prompt_key": "security_audit"
            },
            "performance": {
                "name": "Performance Issues", 
                "description": "Identify performance bottlenecks, inefficient algorithms, etc.",
                "prompt_key": "performance_audit"
            },
            "maintainability": {
                "name": "Code Quality & Maintainability",
                "description": "Check for code smells, complexity, duplication, etc.",
                "prompt_key": "maintainability_audit"
            },
            "best_practices": {
                "name": "Best Practices & Standards",
                "description": "Verify adherence to language/framework best practices",
                "prompt_key": "best_practices_audit"
            },
            "architecture": {
                "name": "Architecture & Design",
                "description": "Evaluate architectural patterns, coupling, cohesion",
                "prompt_key": "architecture_audit"
            }
        }
        
        # Define prompt templates for different audit types
        self.prompt_templates = self._create_prompt_templates()
        
        # Initialize parser
        self.parser = AuditIssueParser()
    
    def _create_prompt_templates(self) -> Dict[str, ChatPromptTemplate]:
        """Create prompt templates for different audit categories."""
        
        # Base system prompt
        system_prompt = """You are CodeSage, an expert static code analysis AI. 
Your task is to analyze source code and identify issues, vulnerabilities, and improvement opportunities.

You will be provided with:
1. A code query or file path to analyze
2. Relevant code context retrieved from the codebase

IMPORTANT OUTPUT FORMAT:
You MUST output a JSON array of issues. Each issue should have this structure:
[
  {{
    "title": "Brief descriptive title",
    "severity": "critical|high|medium|low|info",
    "category": "security|performance|maintainability|best_practices|architecture|misc",
    "description": "Detailed description of the issue",
    "file": "relative/path/to/file.ext",
    "line": 123,  # 0 if not specific
    "confidence": 0.95,  # 0.0 to 1.0
    "recommendation": "Specific fix or improvement suggestion",
    "code_snippet": "Relevant code snippet if applicable"
  }}
]

Only output the JSON array, no additional text or explanation."""
        
        # Category-specific instructions
        category_instructions = {
            "security_audit": """Focus exclusively on SECURITY issues:
- Injection vulnerabilities (SQL, OS, template)
- Authentication/Authorization flaws
- Sensitive data exposure
- XSS, CSRF, SSRF
- Insecure dependencies
- Cryptography misuse
- Input validation issues""",
            
            "performance_audit": """Focus exclusively on PERFORMANCE issues:
- Inefficient algorithms (O(n²) where O(n) possible)
- Unnecessary computations in loops
- Memory leaks or excessive allocations
- Database N+1 query problems
- Synchronous operations blocking event loop
- Unoptimized resource loading""",
            
            "maintainability_audit": """Focus exclusively on MAINTAINABILITY issues:
- High cyclomatic complexity
- Code duplication
- Long functions/methods
- Deep nesting
- Magic numbers/strings
- Poor naming conventions
- Missing comments/documentation""",
            
            "best_practices_audit": """Focus exclusively on BEST PRACTICES:
- Language/framework conventions
- Error handling patterns
- Logging practices
- Configuration management
- Testing practices
- API design principles
- Deprecated API usage""",
            
            "architecture_audit": """Focus exclusively on ARCHITECTURE issues:
- Tight coupling between modules
- Violation of SOLID principles
- Poor separation of concerns
- Monolithic patterns where microservices would help
- Scalability bottlenecks
- Single points of failure"""
        }
        
        # Human template that will receive query and context
        human_template = """Analyze the following code context for issues:

CODE TO ANALYZE: {query}

RELEVANT CODE CONTEXT FROM CODEBASE:
{context}

JSON OUTPUT:"""
        
        # Create templates for each category
        templates = {}
        for key, instruction in category_instructions.items():
            prompt = ChatPromptTemplate.from_messages([
                ("system", system_prompt),
                ("system", instruction),
                ("human", human_template)
            ])
            templates[key] = prompt
        
        # Also create a general audit template
        general_template = ChatPromptTemplate.from_messages([
            ("system", system_prompt),
            ("human", human_template)
        ])
        templates["general_audit"] = general_template
        
        return templates
    
    def _retrieve_relevant_context(self, query: str, k: int = 10) -> str:
        """
        Retrieve relevant code context from vector store.
        
        Args:
            query: The code or query to analyze
            k: Number of relevant chunks to retrieve
            
        Returns:
            Formatted context string
        """
        # Search for similar code
        relevant_docs = self.vector_store.search_similar_code(query, k=k)
        
        if not relevant_docs:
            return "No relevant code context found in the indexed codebase."
        
        # Format context with source information
        context_parts = []
        for i, doc in enumerate(relevant_docs):
            source = doc.metadata.get('source', 'unknown')
            line_info = f" (from {source})"
            context_parts.append(f"[Context {i+1}{line_info}]:\n{doc.page_content}\n")
        
        return "\n---\n".join(context_parts)
    
    def audit_query(self, query: str, category: Optional[str] = None) -> List[Dict[str, Any]]:
        """
        Audit a specific code query or file.
        
        Args:
            query: Code snippet, file path, or natural language query
            category: Specific audit category, or None for general audit
            
        Returns:
            List of audit issues
        """
        logger.info(f"Auditing query: {query[:100]}...")
        
        # Determine which prompt to use
        if category and category in self.audit_categories:
            prompt_key = self.audit_categories[category]["prompt_key"]
        else:
            prompt_key = "general_audit"
        
        
        # Retrieve relevant context
        context = self._retrieve_relevant_context(query)
        
        # Create and run LLM chain
        try:
            # Get the appropriate prompt
            prompt = self.prompt_templates[prompt_key]
            
            # Create chain using LCEL (LangChain Expression Language)
            chain = prompt | self.llm | self.parser
            
            # Run the chain
            result = chain.invoke({"query": query, "context": context})
            
            # If result is a string (old format), parse it
            if isinstance(result, str):
                result = self.parser.parse(result)
            
            # Add context to issues
            for issue in result:
                issue['audit_category'] = category or 'general'
                issue['query'] = query[:200]  # Truncate long queries
                
                # Ensure all required fields exist
                issue.setdefault('title', 'Unnamed Issue')
                issue.setdefault('severity', 'medium')
                issue.setdefault('category', issue.get('audit_category', 'misc'))
                issue.setdefault('description', '')
                issue.setdefault('file', 'unknown')
                issue.setdefault('line', 0)
                issue.setdefault('confidence', 0.5)
                issue.setdefault('recommendation', '')
                issue.setdefault('code_snippet', '')
            
            logger.info(f"Found {len(result)} issues for query")
            return result
            
        except Exception as e:
            logger.error(f"Error during audit: {e}", exc_info=True)
            return [{
                "title": "Audit Error",
                "severity": "info",
                "category": "misc",
                "description": f"Error during analysis: {str(e)}",
                "file": "unknown",
                "line": 0,
                "confidence": 0.0,
                "recommendation": "Check logs for details",
                "audit_category": category or 'general',
                "query": query[:200]
            }]
    
    def audit_file(self, file_path: Path) -> List[Dict[str, Any]]:
        """
        Audit a specific file.
        
        Args:
            file_path: Path to the file to audit
            
        Returns:
            List of audit issues
        """
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                file_content = f.read()
            
            # Use the file content as query
            query = f"File: {file_path}\n\nContent:\n{file_content[:3000]}"  # Truncate very large files
            
            return self.audit_query(query, category=None)
        except Exception as e:
            logger.error(f"Error reading file {file_path}: {e}")
            return []
    
    def full_project_audit(self, sample_files: int = 20) -> Dict[str, Any]:
        """
        Perform a comprehensive audit of the entire project.
        Uses sampling for large codebases.
        
        Args:
            sample_files: Maximum number of files to sample for full audit
            
        Returns:
            Dictionary with audit summary and issues
        """
        logger.info(f"Starting full project audit for: {self.project_name}")
        
        # Get project stats
        stats = self.vector_store.get_collection_stats()
        
        if stats.get('total_chunks', 0) == 0:
            logger.warning("Project not indexed. Please index first.")
            return {
                "project": self.project_name,
                "status": "error",
                "message": "Project not indexed",
                "issues": []
            }
        
        # Sample files from the codebase
        all_files = self.vector_store.search_by_metadata(
            metadata_filter={},
            limit=sample_files * 5  # Get more to account for filtering
        )
        
        # Get unique files
        unique_files = {}
        for doc in all_files:
            source = doc.metadata.get('source', 'unknown')
            if source not in unique_files:
                unique_files[source] = doc
        
        sampled_files = list(unique_files.values())[:sample_files]
        
        # Audit each sampled file
        all_issues = []
        for i, doc in enumerate(sampled_files):
            source = doc.metadata.get('source', 'unknown')
            logger.info(f"Auditing file {i+1}/{len(sampled_files)}: {source}")
            
            # Use the document content as query
            query = f"File: {source}\n\nContent:\n{doc.page_content[:2000]}"
            
            # Run audit for each category
            for category in self.audit_categories.keys():
                issues = self.audit_query(query, category=category)
                all_issues.extend(issues)
            
            # Also run general audit
            general_issues = self.audit_query(query, category=None)
            all_issues.extend(general_issues)
        
        # Remove duplicates (same file, line, and title)
        unique_issues = []
        seen = set()
        for issue in all_issues:
            key = (issue.get('file'), issue.get('line'), issue.get('title'))
            if key not in seen:
                seen.add(key)
                unique_issues.append(issue)
        
        # Generate summary
        severity_counts = {}
        category_counts = {}
        
        for issue in unique_issues:
            severity = issue.get('severity', 'info')
            category = issue.get('category', 'misc')
            
            severity_counts[severity] = severity_counts.get(severity, 0) + 1
            category_counts[category] = category_counts.get(category, 0) + 1
        
        summary = {
            "project": self.project_name,
            "status": "completed",
            "total_files_sampled": len(sampled_files),
            "total_issues_found": len(unique_issues),
            "severity_distribution": severity_counts,
            "category_distribution": category_counts,
            "stats": stats
        }
        
        logger.info(f"Project audit complete. Found {len(unique_issues)} unique issues.")
        
        return {
            "summary": summary,
            "issues": unique_issues
        }


# Factory function for easy access
def get_auditor(project_name: Optional[str] = None) -> CodeAuditor:
    """Get or create an auditor instance for a project."""
    return CodeAuditor(project_name)