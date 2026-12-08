// CodeSage Web UI JavaScript

// Global state
let currentProject = null;
let currentAuditResults = null;

// DOM Elements
const dropArea = document.getElementById('dropArea');
const fileInput = document.getElementById('fileInput');
const fileList = document.getElementById('fileList');
const projectsGrid = document.getElementById('projectsGrid');
const emptyProjects = document.getElementById('emptyProjects');
const resultsSection = document.getElementById('resultsSection');
const issuesContainer = document.getElementById('issuesContainer');
const severityStats = document.getElementById('severityStats');
const resultsSubtitle = document.getElementById('resultsSubtitle');

// Initialize
document.addEventListener('DOMContentLoaded', () => {
    setupDragAndDrop();
    loadProjects();
    checkHealth();
});

// Setup drag and drop
function setupDragAndDrop() {
    dropArea.addEventListener('click', () => fileInput.click());
    
    ['dragenter', 'dragover', 'dragleave', 'drop'].forEach(eventName => {
        dropArea.addEventListener(eventName, preventDefaults, false);
    });
    
    function preventDefaults(e) {
        e.preventDefault();
        e.stopPropagation();
    }
    
    ['dragenter', 'dragover'].forEach(eventName => {
        dropArea.addEventListener(eventName, () => {
            dropArea.classList.add('dragover');
        }, false);
    });
    
    ['dragleave', 'drop'].forEach(eventName => {
        dropArea.addEventListener(eventName, () => {
            dropArea.classList.remove('dragover');
        }, false);
    });
    
    dropArea.addEventListener('drop', handleDrop, false);
    fileInput.addEventListener('change', handleFileSelect, false);
}

function handleDrop(e) {
    const dt = e.dataTransfer;
    const files = dt.files;
    handleFiles(files);
}

function handleFileSelect(e) {
    const files = e.target.files;
    handleFiles(files);
}

function handleFiles(files) {
    fileList.innerHTML = '';
    const fileArray = Array.from(files);
    
    fileArray.forEach((file) => {
        const div = document.createElement('div');
        div.className = 'file-item';
        const safeName = escapeHtml(file.webkitRelativePath || file.name);
        div.innerHTML = `
            <i class="fas fa-file-code"></i>
            <span>${safeName}</span>
            <span class="file-size">(${formatFileSize(file.size)})</span>
        `;
        fileList.appendChild(div);
    });
    
    if (fileArray.length > 0) {
        fileList.style.display = 'block';
    }
}

function formatFileSize(bytes) {
    if (bytes === 0) return '0 Bytes';
    const k = 1024;
    const sizes = ['Bytes', 'KB', 'MB', 'GB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + ' ' + sizes[i];
}

// Upload project
async function uploadProject() {
    const projectName = document.getElementById('projectName').value;
    const files = fileInput.files;
    
    if (!projectName) {
        alert('Please enter a project name');
        return;
    }
    
    if (files.length === 0) {
        alert('Please select files to upload');
        return;
    }
    
    const formData = new FormData();
    formData.append('project_name', projectName);
    
    for (let i = 0; i < files.length; i++) {
        formData.append('files', files[i]);
    }
    
    // Show progress
    const progressContainer = document.getElementById('progressContainer');
    const progressBar = document.getElementById('progressBar');
    const progressText = document.getElementById('progressText');
    
    progressContainer.style.display = 'block';
    progressBar.style.width = '0%';
    progressText.textContent = 'Uploading files...';
    
    try {
        // Simulate progress
        let progress = 0;
        const interval = setInterval(() => {
            progress += 10;
            progressBar.style.width = progress + '%';
            if (progress >= 90) clearInterval(interval);
        }, 200);
        
        const response = await fetch('/api/projects', {
            method: 'POST',
            body: formData
        });
        
        clearInterval(interval);
        progressBar.style.width = '100%';
        progressText.textContent = 'Indexing complete!';
        
        const result = await response.json();
        
        if (result.success) {
            showNotification('✅ Project indexed successfully!', 'success');
            loadProjects();
            
            // Run initial audit
            setTimeout(() => runAudit(projectName, 'security'), 1000);
        } else {
            showNotification('❌ Failed to index project', 'error');
        }
        
        setTimeout(() => {
            progressContainer.style.display = 'none';
        }, 2000);
        
    } catch (error) {
        console.error('Upload error:', error);
        showNotification('❌ Upload failed: ' + error.message, 'error');
        progressContainer.style.display = 'none';
    }
}

// Analyze single file
async function analyzeSingleFile() {
    const fileInput = document.getElementById('singleFile');
    const auditType = document.getElementById('auditType').value;
    
    if (!fileInput.files[0]) {
        alert('Please select a file to analyze');
        return;
    }
    
    const formData = new FormData();
    formData.append('file', fileInput.files[0]);
    formData.append('audit_type', auditType);
    
    showLoading('Analyzing file...');
    
    try {
        const response = await fetch('/api/analyze-file', {
            method: 'POST',
            body: formData
        });
        
        const result = await response.json();
        
        if (result.success) {
            currentAuditResults = result;
            displayResults(result);
            showNotification('✅ Analysis complete!', 'success');
        } else {
            showNotification('❌ Analysis failed', 'error');
        }
        
    } catch (error) {
        console.error('Analysis error:', error);
        showNotification('❌ Analysis failed: ' + error.message, 'error');
    }
    
    hideLoading();
}

// Run audit on project
async function runAudit(projectName, auditType = 'security') {
    showLoading(`Running ${auditType} audit...`);
    
    const formData = new FormData();
    formData.append('project_name', projectName);
    formData.append('audit_type', auditType);
    
    try {
        const response = await fetch('/api/audit', {
            method: 'POST',
            body: formData
        });
        
        const result = await response.json();
        
        if (result.success) {
            currentProject = projectName;
            currentAuditResults = result.result;
            displayResults(result.result, `${projectName} - ${auditType} audit`);
            showNotification('✅ Audit complete!', 'success');
        } else {
            showNotification('❌ Audit failed', 'error');
        }
        
    } catch (error) {
        console.error('Audit error:', error);
        showNotification('❌ Audit failed: ' + error.message, 'error');
    }
    
    hideLoading();
}

// Display results
function displayResults(result, subtitle = '') {
    resultsSection.style.display = 'block';
    resultsSubtitle.textContent = subtitle || 'Audit Results';
    
    const issues = result.issues || [];
    const summary = result.summary || {};
    
    // Display severity stats
    const severityCounts = summary.severity_counts || summary.severity_distribution || {};
    severityStats.innerHTML = '';
    
    const allowedSeverities = new Set(['critical', 'high', 'medium', 'low', 'info']);

    Object.entries(severityCounts).forEach(([severity, count]) => {
        const safeSev = allowedSeverities.has(severity) ? severity : 'info';
        const stat = document.createElement('div');
        stat.className = 'severity-stat';
        stat.innerHTML = `
            <span class="severity-badge ${safeSev}">${escapeHtml(severity.toUpperCase())}</span>
            <span class="stat-count">${Number(count) || 0} issues</span>
        `;
        severityStats.appendChild(stat);
    });
    
    // Display issues
    issuesContainer.innerHTML = '';
    
    if (issues.length === 0) {
        issuesContainer.innerHTML = `
            <div class="empty-state">
                <i class="fas fa-check-circle"></i>
                <p>✅ No issues found! Your code looks clean and secure.</p>
            </div>
        `;
        return;
    }
    
    issues.forEach(issue => {
        const rawSeverity = String(issue.severity || 'medium').toLowerCase();
        const safeSeverity = allowedSeverities.has(rawSeverity) ? rawSeverity : 'info';
        const issueCard = document.createElement('div');
        issueCard.className = `issue-card ${safeSeverity}`;

        const confidence = ((Number(issue.confidence) || 0) * 100).toFixed(0);
        const line = Number(issue.line) || 0;

        issueCard.innerHTML = `
            <div class="issue-header">
                <h3 class="issue-title">${escapeHtml(issue.title || 'Untitled Issue')}</h3>
                <span class="severity-badge ${safeSeverity}">${escapeHtml(safeSeverity.toUpperCase())}</span>
            </div>
            <div class="issue-meta">
                <span><i class="fas fa-folder"></i> ${escapeHtml(issue.file || 'unknown')}:${line}</span>
                <span><i class="fas fa-tag"></i> ${escapeHtml(issue.category || 'misc')}</span>
                <span><i class="fas fa-chart-line"></i> ${confidence}% confidence</span>
            </div>
            <p class="issue-description">${escapeHtml(issue.description || 'No description provided.')}</p>
            ${issue.code_snippet ? `<pre class="code-snippet">${escapeHtml(issue.code_snippet)}</pre>` : ''}
            ${issue.recommendation ? `
                <div class="recommendation">
                    <strong>✅ Recommendation:</strong> ${escapeHtml(issue.recommendation)}
                </div>
            ` : ''}
        `;

        issuesContainer.appendChild(issueCard);
    });
    
    // Scroll to results
    resultsSection.scrollIntoView({ behavior: 'smooth' });
}

// Export results
async function exportResults(format) {
    if (!currentProject) {
        showNotification('❌ No project selected', 'error');
        return;
    }
    
    try {
        const response = await fetch(`/api/export/${currentProject}?format=${format}`);
        
        if (format === 'json') {
            const data = await response.json();
            downloadJSON(data, `codesage-audit-${currentProject}.json`);
        } else if (format === 'html') {
            const html = await response.text();
            downloadHTML(html, `codesage-report-${currentProject}.html`);
        }
        
        showNotification(`✅ Report exported as ${format.toUpperCase()}`, 'success');
    } catch (error) {
        console.error('Export error:', error);
        showNotification('❌ Export failed', 'error');
    }
}

function downloadJSON(data, filename) {
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
}

function downloadHTML(html, filename) {
    const blob = new Blob([html], { type: 'text/html' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
}

// Load projects
async function loadProjects() {
    try {
        const response = await fetch('/api/projects');
        const result = await response.json();
        
        projectsGrid.innerHTML = '';
        
        if (result.projects.length === 0) {
            projectsGrid.appendChild(emptyProjects.cloneNode(true));
            return;
        }
        
        result.projects.forEach(projectName => {
            const projectCard = document.createElement('div');
            projectCard.className = 'project-card';

            const header = document.createElement('div');
            header.className = 'project-header';

            const title = document.createElement('h3');
            title.className = 'project-name';
            title.textContent = projectName;

            const actions = document.createElement('div');
            actions.className = 'project-actions';

            const secBtn = document.createElement('button');
            secBtn.className = 'btn btn-sm';
            secBtn.innerHTML = '<i class="fas fa-shield-alt"></i> Security';
            secBtn.addEventListener('click', () => runAudit(projectName, 'security'));

            const fullBtn = document.createElement('button');
            fullBtn.className = 'btn btn-sm';
            fullBtn.innerHTML = '<i class="fas fa-search"></i> Full';
            fullBtn.addEventListener('click', () => runAudit(projectName, 'full'));

            const delBtn = document.createElement('button');
            delBtn.className = 'btn btn-sm btn-outline';
            delBtn.innerHTML = '<i class="fas fa-trash"></i>';
            delBtn.addEventListener('click', () => deleteProject(projectName));

            actions.append(secBtn, fullBtn, delBtn);
            header.append(title, actions);

            const statsDiv = document.createElement('div');
            statsDiv.className = 'project-stats';
            statsDiv.innerHTML = '<span><i class="fas fa-clock"></i> Indexed</span>';

            projectCard.append(header, statsDiv);
            projectsGrid.appendChild(projectCard);
        });
        
    } catch (error) {
        console.error('Failed to load projects:', error);
    }
}

// Delete project
async function deleteProject(projectName) {
    if (!confirm(`Delete project "${projectName}"? This will remove all indexed data.`)) {
        return;
    }
    
    try {
        const response = await fetch(`/api/projects/${projectName}`, {
            method: 'DELETE'
        });
        
        const result = await response.json();
        
        if (result.success) {
            showNotification('✅ Project deleted', 'success');
            loadProjects();
            
            if (currentProject === projectName) {
                currentProject = null;
                resultsSection.style.display = 'none';
            }
        }
    } catch (error) {
        console.error('Delete error:', error);
        showNotification('❌ Failed to delete project', 'error');
    }
}

// Utility functions
function showNotification(message, type = 'info') {
    // Create notification element
    const notification = document.createElement('div');
    notification.className = `notification ${type}`;
    notification.textContent = message;
    notification.style.cssText = `
        position: fixed;
        top: 20px;
        right: 20px;
        padding: 15px 20px;
        background: ${type === 'success' ? '#48bb78' : type === 'error' ? '#f56565' : '#4299e1'};
        color: white;
        border-radius: 8px;
        box-shadow: 0 5px 15px rgba(0,0,0,0.2);
        z-index: 10000;
        animation: slideIn 0.3s ease;
    `;
    
    document.body.appendChild(notification);
    
    setTimeout(() => {
        notification.style.animation = 'slideOut 0.3s ease';
        setTimeout(() => notification.remove(), 300);
    }, 3000);
}

function showLoading(message) {
    // Simple loading indicator
    const loading = document.createElement('div');
    loading.id = 'loading';
    loading.innerHTML = `
        <div style="position: fixed; top: 0; left: 0; width: 100%; height: 100%; background: rgba(255,255,255,0.9); display: flex; justify-content: center; align-items: center; z-index: 9999;">
            <div style="text-align: center;">
                <div class="spinner" style="border: 4px solid #f3f3f3; border-top: 4px solid #667eea; border-radius: 50%; width: 50px; height: 50px; animation: spin 1s linear infinite; margin: 0 auto 20px;"></div>
                <p>${message}</p>
            </div>
        </div>
        <style>
            @keyframes spin {
                0% { transform: rotate(0deg); }
                100% { transform: rotate(360deg); }
            }
        </style>
    `;
    document.body.appendChild(loading);
}

function hideLoading() {
    const loading = document.getElementById('loading');
    if (loading) loading.remove();
}

function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML;
}

async function checkHealth() {
    try {
        const response = await fetch('/api/health');
        const health = await response.json();
        console.log('CodeSage Health:', health);
    } catch (error) {
        console.warn('Health check failed - server may not be running');
    }
}