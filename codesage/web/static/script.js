// CodeSage Web UI JavaScript (100% offline, zero external dependencies)

let currentProject = null;
let currentAuditResults = null;
let selectedFiles = [];

const dropArea = document.getElementById('dropArea');
const fileInput = document.getElementById('fileInput');
const fileList = document.getElementById('fileList');
const projectsGrid = document.getElementById('projectsGrid');
const emptyProjects = document.getElementById('emptyProjects');
const resultsSection = document.getElementById('resultsSection');
const issuesContainer = document.getElementById('issuesContainer');
const severityStats = document.getElementById('severityStats');
const resultsSubtitle = document.getElementById('resultsSubtitle');
const queryProjectSelect = document.getElementById('queryProjectSelect');

document.addEventListener('DOMContentLoaded', () => {
    setupDragAndDrop();
    setupEventListeners();
    loadProjects();
    checkHealth();
});

function setupEventListeners() {
    document.getElementById('uploadProjectBtn').addEventListener('click', uploadProject);
    document.getElementById('clearFilesBtn').addEventListener('click', clearSelectedFiles);
    document.getElementById('analyzeSingleBtn').addEventListener('click', analyzeSingleFile);
    document.getElementById('runCustomQueryBtn').addEventListener('click', runCustomQueryAudit);
    document.getElementById('exportJsonBtn').addEventListener('click', () => exportResults('json'));
    document.getElementById('exportHtmlBtn').addEventListener('click', () => exportResults('html'));
    document.getElementById('exportSarifBtn').addEventListener('click', () => exportResults('sarif'));

    const navToggle = document.getElementById('navToggle');
    const navLinks = document.getElementById('navLinks');
    if (navToggle && navLinks) {
        navToggle.addEventListener('click', () => {
            const isOpen = navLinks.classList.toggle('open');
            navToggle.setAttribute('aria-expanded', String(isOpen));
        });
    }
}

function setupDragAndDrop() {
    dropArea.addEventListener('click', () => fileInput.click());
    dropArea.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            fileInput.click();
        }
    });

    ['dragenter', 'dragover', 'dragleave', 'drop'].forEach((eventName) => {
        dropArea.addEventListener(eventName, (e) => {
            e.preventDefault();
            e.stopPropagation();
        }, false);
    });

    ['dragenter', 'dragover'].forEach((eventName) => {
        dropArea.addEventListener(eventName, () => dropArea.classList.add('dragover'), false);
    });

    ['dragleave', 'drop'].forEach((eventName) => {
        dropArea.addEventListener(eventName, () => dropArea.classList.remove('dragover'), false);
    });

    dropArea.addEventListener('drop', (e) => {
        handleFiles(e.dataTransfer.files);
    }, false);
    fileInput.addEventListener('change', (e) => {
        handleFiles(e.target.files);
    }, false);
}

function handleFiles(files) {
    selectedFiles = Array.from(files);
    fileList.innerHTML = '';

    selectedFiles.forEach((file) => {
        const div = document.createElement('div');
        div.className = 'file-item';
        const nameSpan = document.createElement('span');
        nameSpan.textContent = file.webkitRelativePath || file.name;
        const sizeSpan = document.createElement('span');
        sizeSpan.className = 'file-size';
        sizeSpan.textContent = `(${formatFileSize(file.size)})`;
        div.append(nameSpan, sizeSpan);
        fileList.appendChild(div);
    });

    fileList.style.display = selectedFiles.length > 0 ? 'block' : 'none';
}

function clearSelectedFiles() {
    selectedFiles = [];
    fileInput.value = '';
    fileList.innerHTML = '';
    fileList.style.display = 'none';
}

function formatFileSize(bytes) {
    if (bytes === 0) return '0 Bytes';
    const k = 1024;
    const sizes = ['Bytes', 'KB', 'MB', 'GB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return `${parseFloat((bytes / Math.pow(k, i)).toFixed(2))} ${sizes[i]}`;
}

async function parseErrorDetail(response, fallback) {
    try {
        const data = await response.json();
        return data.detail || data.message || fallback;
    } catch {
        return `${fallback} (HTTP ${response.status})`;
    }
}

async function uploadProject() {
    const projectName = document.getElementById('projectName').value.trim();

    if (!projectName) {
        showNotification('Please enter a project name', 'error');
        return;
    }
    if (selectedFiles.length === 0) {
        showNotification('Please select or drop files to upload', 'error');
        return;
    }

    const formData = new FormData();
    formData.append('project_name', projectName);
    selectedFiles.forEach((file) => {
        const relName = file.webkitRelativePath || file.name;
        formData.append('files', file, relName);
    });

    const progressContainer = document.getElementById('progressContainer');
    const progressBar = document.getElementById('progressBar');
    const progressText = document.getElementById('progressText');

    progressContainer.style.display = 'block';
    progressBar.style.width = '35%';
    progressText.textContent = `Uploading & indexing ${selectedFiles.length} file(s)...`;

    try {
        const response = await fetch('/api/projects', {
            method: 'POST',
            body: formData,
        });

        if (!response.ok) {
            throw new Error(await parseErrorDetail(response, 'Failed to index project'));
        }

        const result = await response.json();
        progressBar.style.width = '100%';
        progressText.textContent = 'Indexing complete!';
        showNotification('Project indexed successfully!', 'success');
        await loadProjects();
        setTimeout(() => runAudit(projectName, 'security'), 400);
    } catch (error) {
        console.error('Upload error:', error);
        showNotification(`Upload failed: ${error.message}`, 'error');
    } finally {
        setTimeout(() => {
            progressContainer.style.display = 'none';
        }, 1500);
    }
}

async function analyzeSingleFile() {
    const singleFileInput = document.getElementById('singleFile');
    const auditType = document.getElementById('auditType').value;

    if (!singleFileInput.files[0]) {
        showNotification('Please select a file to analyze', 'error');
        return;
    }

    const formData = new FormData();
    formData.append('file', singleFileInput.files[0]);
    formData.append('audit_type', auditType);

    showLoading('Analyzing file...');

    try {
        const response = await fetch('/api/analyze-file', {
            method: 'POST',
            body: formData,
        });
        if (!response.ok) {
            throw new Error(await parseErrorDetail(response, 'Analysis failed'));
        }
        const result = await response.json();
        currentProject = null;
        currentAuditResults = result;
        displayResults(result, `${result.filename} - ${auditType} audit`);
        showNotification('Analysis complete!', 'success');
    } catch (error) {
        console.error('Analysis error:', error);
        showNotification(`Analysis failed: ${error.message}`, 'error');
    } finally {
        hideLoading();
    }
}

async function runCustomQueryAudit() {
    const projectName = queryProjectSelect.value;
    const customQuery = document.getElementById('customQuery').value.trim();
    const auditType = document.getElementById('auditType').value;

    if (!projectName) {
        showNotification('Select a target project first', 'error');
        return;
    }
    if (!customQuery) {
        showNotification('Enter a code snippet or question to audit', 'error');
        return;
    }

    await runAudit(projectName, auditType === 'full' ? 'custom' : auditType, customQuery);
}

async function runAudit(projectName, auditType = 'security', customQuery = null) {
    showLoading(`Running ${auditType} audit on ${projectName}...`);

    const formData = new FormData();
    formData.append('project_name', projectName);
    formData.append('audit_type', auditType);
    if (customQuery) {
        formData.append('custom_query', customQuery);
    }

    try {
        const response = await fetch('/api/audit', {
            method: 'POST',
            body: formData,
        });
        if (!response.ok) {
            throw new Error(await parseErrorDetail(response, 'Audit failed'));
        }
        const result = await response.json();
        currentProject = projectName;
        currentAuditResults = result.result;
        displayResults(result.result, `${projectName} - ${auditType} audit`);
        showNotification('Audit complete!', 'success');
    } catch (error) {
        console.error('Audit error:', error);
        showNotification(`Audit failed: ${error.message}`, 'error');
    } finally {
        hideLoading();
    }
}

function displayResults(result, subtitle = '') {
    resultsSection.style.display = 'block';
    resultsSubtitle.textContent = subtitle || 'Audit Results';

    const issues = result.issues || [];
    const summary = result.summary || {};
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

    issuesContainer.innerHTML = '';

    if (issues.length === 0) {
        issuesContainer.innerHTML = `
            <div class="empty-state">
                <p>No issues found! Your code looks clean and secure.</p>
            </div>
        `;
        return;
    }

    issues.forEach((issue) => {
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
                <span>File: ${escapeHtml(issue.file || 'unknown')}:${line}</span>
                <span>Category: ${escapeHtml(issue.category || 'misc')}</span>
                <span>Confidence: ${confidence}%</span>
            </div>
            <p class="issue-description">${escapeHtml(issue.description || 'No description provided.')}</p>
            ${issue.code_snippet ? `<pre class="code-snippet">${escapeHtml(issue.code_snippet)}</pre>` : ''}
            ${issue.recommendation ? `
                <div class="recommendation">
                    <strong>Recommendation:</strong> ${escapeHtml(issue.recommendation)}
                </div>
            ` : ''}
        `;

        issuesContainer.appendChild(issueCard);
    });

    resultsSection.scrollIntoView({ behavior: 'smooth' });
}

async function exportResults(format) {
    if (!currentProject && !currentAuditResults) {
        showNotification('No audit results to export', 'error');
        return;
    }

    // Export single-file / in-memory results directly when no project is active
    if (!currentProject && currentAuditResults) {
        if (format === 'json') {
            downloadBlob(JSON.stringify(currentAuditResults, null, 2), 'codesage-single-file.json', 'application/json');
            showNotification('Report exported as JSON', 'success');
        } else {
            showNotification('HTML export is supported for indexed projects', 'info');
        }
        return;
    }

    try {
        const url = `/api/export/${encodeURIComponent(currentProject)}?format=${encodeURIComponent(format)}`;
        const response = await fetch(url);
        if (!response.ok) {
            throw new Error(await parseErrorDetail(response, 'Export failed'));
        }

        if (format === 'json') {
            const data = await response.json();
            downloadBlob(JSON.stringify(data, null, 2), `codesage-audit-${currentProject}.json`, 'application/json');
        } else if (format === 'sarif') {
            const data = await response.json();
            downloadBlob(JSON.stringify(data, null, 2), `codesage-audit-${currentProject}.sarif`, 'application/sarif+json');
        } else if (format === 'html') {
            const html = await response.text();
            downloadBlob(html, `codesage-report-${currentProject}.html`, 'text/html');
        }

        showNotification(`Report exported as ${format.toUpperCase()}`, 'success');
    } catch (error) {
        console.error('Export error:', error);
        showNotification(`Export failed: ${error.message}`, 'error');
    }
}

function downloadBlob(content, filename, mimeType) {
    const blob = new Blob([content], { type: mimeType });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
}

async function loadProjects() {
    try {
        const response = await fetch('/api/projects');
        if (!response.ok) {
            throw new Error(`HTTP ${response.status}`);
        }
        const result = await response.json();

        projectsGrid.innerHTML = '';
        queryProjectSelect.innerHTML = '<option value="">-- Select an indexed project --</option>';

        if (result.projects.length === 0) {
            projectsGrid.appendChild(emptyProjects.cloneNode(true));
            return;
        }

        result.projects.forEach((projectName) => {
            const opt = document.createElement('option');
            opt.value = projectName;
            opt.textContent = projectName;
            queryProjectSelect.appendChild(opt);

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
            secBtn.type = 'button';
            secBtn.textContent = 'Security';
            secBtn.addEventListener('click', () => runAudit(projectName, 'security'));

            const fullBtn = document.createElement('button');
            fullBtn.className = 'btn btn-sm';
            fullBtn.type = 'button';
            fullBtn.textContent = 'Full';
            fullBtn.addEventListener('click', () => runAudit(projectName, 'full'));

            const delBtn = document.createElement('button');
            delBtn.className = 'btn btn-sm btn-outline';
            delBtn.type = 'button';
            delBtn.setAttribute('aria-label', `Delete ${projectName}`);
            delBtn.textContent = 'Delete';
            delBtn.addEventListener('click', () => deleteProject(projectName));

            actions.append(secBtn, fullBtn, delBtn);
            header.append(title, actions);

            const statsDiv = document.createElement('div');
            statsDiv.className = 'project-stats';
            statsDiv.textContent = 'Status: Indexed locally';

            projectCard.append(header, statsDiv);
            projectsGrid.appendChild(projectCard);
        });
    } catch (error) {
        console.error('Failed to load projects:', error);
    }
}

async function deleteProject(projectName) {
    if (!confirm(`Delete project "${projectName}"? This will remove all indexed data.`)) {
        return;
    }

    try {
        const response = await fetch(`/api/projects/${encodeURIComponent(projectName)}`, {
            method: 'DELETE',
        });
        if (!response.ok) {
            throw new Error(await parseErrorDetail(response, 'Failed to delete project'));
        }
        const result = await response.json();

        if (result.success) {
            showNotification('Project deleted', 'success');
            await loadProjects();
            if (currentProject === projectName) {
                currentProject = null;
                resultsSection.style.display = 'none';
            }
        }
    } catch (error) {
        console.error('Delete error:', error);
        showNotification(`Delete failed: ${error.message}`, 'error');
    }
}

function showNotification(message, type = 'info') {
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
    hideLoading();
    const loading = document.createElement('div');
    loading.id = 'loading';
    loading.className = 'loading-overlay';
    loading.innerHTML = `
        <div class="loading-box">
            <div class="spinner"></div>
            <p id="loadingMessage"></p>
        </div>
    `;
    loading.querySelector('#loadingMessage').textContent = message;
    document.body.appendChild(loading);
}

function hideLoading() {
    document.querySelectorAll('#loading').forEach((el) => el.remove());
}

function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = String(text ?? '');
    return div.innerHTML;
}

async function checkHealth() {
    try {
        const response = await fetch('/api/health');
        const health = await response.json();
        console.log('CodeSage Health:', health);
    } catch {
        console.warn('Health check failed - server may not be running');
    }
}
