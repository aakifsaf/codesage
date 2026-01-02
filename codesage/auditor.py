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
        """
        original_text = text
        text = text.strip()
        
        # Strategy 1: Try direct JSON parse
        try:
            issues = json.loads(text)
            if isinstance(issues, list):
                return self._validate_issues(issues)
        except json.JSONDecodeError:
            pass
        
        # Strategy 2: Try to extract JSON from markdown code blocks
        import re
        
        # Try to find JSON in ```json ... ``` or ``` ... ```
        json_patterns = [
            r'```json\s*(.*?)\s*```',  # ```json ... ```
            r'```\s*(.*?)\s*```',      # ``` ... ```
            r'\[\s*\{.*?\}\s*\]',      # Raw JSON array in text
        ]
        
        for pattern in json_patterns:
            matches = re.findall(pattern, text, re.DOTALL)
            for match in matches:
                try:
                    issues = json.loads(match.strip())
                    if isinstance(issues, list):
                        validated = self._validate_issues(issues)
                        if validated:
                            return validated
                except:
                    continue
        
        # Strategy 3: Try to find JSON-like structures
        try:
            # Look for array of objects pattern
            start = text.find('[')
            end = text.rfind(']') + 1
            if start != -1 and end > start:
                json_str = text[start:end]
                issues = json.loads(json_str)
                if isinstance(issues, list):
                    return self._validate_issues(issues)
        except:
            pass
        
        # Strategy 4: If all else fails, create structured output from text
        logger.warning(f"Could not parse LLM response as JSON. Creating structured fallback.")
        return self._create_fallback_issue(original_text)
    
    def _validate_issues(self, issues: List[Any]) -> List[Dict[str, Any]]:
        """Validate and clean issue objects."""
        validated = []
        for issue in issues:
            if isinstance(issue, dict):
                # Ensure all required fields exist
                clean_issue = {
                    "title": issue.get("title", "Unnamed Issue"),
                    "severity": issue.get("severity", "medium"),
                    "category": issue.get("category", "misc"),
                    "description": issue.get("description", ""),
                    "file": issue.get("file", "unknown"),
                    "line": issue.get("line", 0),
                    "confidence": min(max(float(issue.get("confidence", 0.5)), 0.0), 1.0),
                    "recommendation": issue.get("recommendation", ""),
                    "code_snippet": issue.get("code_snippet", "")
                }
                validated.append(clean_issue)
        return validated
    
    def _create_fallback_issue(self, text: str) -> List[Dict[str, Any]]:
        """Create a structured issue from unparsable text."""
        # Extract key information from text
        lines = text.split('\n')
        title = "Analysis Output"
        description = text[:500] + "..." if len(text) > 500 else text
        
        # Try to extract severity from text
        severity = "info"
        for line in lines:
            line_lower = line.lower()
            if any(word in line_lower for word in ["critical", "severe", "dangerous"]):
                severity = "critical"
                break
            elif any(word in line_lower for word in ["high", "major", "important"]):
                severity = "high"
                break
            elif any(word in line_lower for word in ["medium", "moderate"]):
                severity = "medium"
                break
            elif any(word in line_lower for word in ["low", "minor"]):
                severity = "low"
                break
        
        return [{
            "title": title,
            "severity": severity,
            "category": "misc",
            "description": description,
            "file": "unknown",
            "line": 0,
            "confidence": 0.3,
            "recommendation": "LLM response format issue. Check prompts.",
            "code_snippet": ""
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
        system_prompt = """You are CodeSage, a static code analysis AI. You MUST output ONLY valid JSON.

OUTPUT FORMAT RULES:
1. Output MUST be a JSON array
2. Each item in array MUST be a JSON object
3. Each object MUST have these 9 exact fields (no more, no less):
   - "title": string
   - "severity": "critical" or "high" or "medium" or "low" or "info"
   - "category": "security" or "performance" or "maintainability" or "best_practices" or "architecture" or "misc"
   - "description": string
   - "file": string (filename or "unknown")
   - "line": number (0 if unknown)
   - "confidence": number between 0.0 and 1.0
   - "recommendation": string
   - "code_snippet": string (can be empty)

4. DO NOT include any text, markdown, explanations, or formatting outside the JSON array.
5. DO NOT use triple backticks, comments, or additional text.
6. The ENTIRE response must be parseable by json.loads()

EXAMPLE OUTPUT:
[{{
    "title": "SQL Injection", 
    "severity": "critical", 
    "category": "security", 
    "description": "Direct string interpolation in SQL query", 
    "file": "auth.py", 
    "line": 15, 
    "confidence": 0.95, 
    "recommendation": "Use parameterized queries", 
    "code_snippet": "query = f'SELECT * FROM users WHERE username = {{username}}'"
    }}]

Now analyze the code and output JSON ONLY:"""
        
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