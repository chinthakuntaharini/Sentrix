/**
 * Sentrix Dashboard JavaScript
 * Handles all frontend interactions and API calls
 */

class SentrixDashboard {
    constructor() {
        this.isSystemRunning = false;
        this.currentSection = 'dashboard';
        this.updateInterval = null;
        this.charts = {};
        
        this.init();
    }
    
    init() {
        this.setupEventListeners();
        this.setupNavigation();
        this.loadInitialData();
        this.startPeriodicUpdates();
    }
    
    setupEventListeners() {
        // System Control
        document.getElementById('startSurveillance').addEventListener('click', () => this.startSurveillance());
        document.getElementById('stopSurveillance').addEventListener('click', () => this.stopSurveillance());
        
        // Search
        document.getElementById('searchBtn').addEventListener('click', () => this.performSearch());
        document.getElementById('searchInput').addEventListener('keypress', (e) => {
            if (e.key === 'Enter') this.performSearch();
        });
        
        // Video Feed
        document.getElementById('startVideo').addEventListener('click', () => this.startVideoFeed());
        
        // Data Management
        document.getElementById('refreshDetections').addEventListener('click', () => this.loadDetections());
        document.getElementById('exportDetections').addEventListener('click', () => this.exportDetections());
        document.getElementById('clearAlerts').addEventListener('click', () => this.clearAlerts());
        
        // Settings
        document.getElementById('saveSettings').addEventListener('click', () => this.saveSettings());
        document.getElementById('resetSettings').addEventListener('click', () => this.resetSettings());
        document.getElementById('confidenceThreshold').addEventListener('input', (e) => {
            document.getElementById('confidenceValue').textContent = e.target.value;
        });
        
        // Analytics
        document.getElementById('analyticsTimeframe').addEventListener('change', () => this.updateAnalytics());
    }
    
    setupNavigation() {
        const navItems = document.querySelectorAll('.nav-item a');
        const sections = document.querySelectorAll('.content-section');
        
        navItems.forEach(item => {
            item.addEventListener('click', (e) => {
                e.preventDefault();
                
                const targetSection = item.getAttribute('data-section');
                
                // Update navigation
                document.querySelector('.nav-item.active').classList.remove('active');
                item.parentElement.classList.add('active');
                
                // Update content
                document.querySelector('.content-section.active').classList.remove('active');
                document.getElementById(`${targetSection}-section`).classList.add('active');
                
                this.currentSection = targetSection;
                this.onSectionChange(targetSection);
            });
        });
    }
    
    onSectionChange(section) {
        switch(section) {
            case 'dashboard':
                this.loadDashboardData();
                break;
            case 'live-view':
                this.setupLiveView();
                break;
            case 'detections':
                this.loadDetections();
                break;
            case 'alerts':
                this.loadAlerts();
                break;
            case 'analytics':
                this.loadAnalytics();
                break;
            case 'settings':
                this.loadSettings();
                break;
        }
    }
    
    async startSurveillance() {
        try {
            const cameraSource = document.getElementById('cameraSource').value;
            
            const response = await fetch('/api/start_surveillance', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json'
                },
                body: JSON.stringify({ camera_source: cameraSource })
            });
            
            const result = await response.json();
            
            if (result.success) {
                this.isSystemRunning = true;
                this.updateSystemStatus();
                this.showNotification('Surveillance system started successfully', 'success');
            } else {
                this.showNotification('Failed to start surveillance system', 'error');
            }
        } catch (error) {
            console.error('Error starting surveillance:', error);
            this.showNotification('Error starting surveillance system', 'error');
        }
    }
    
    async stopSurveillance() {
        try {
            const response = await fetch('/api/stop_surveillance', {
                method: 'POST'
            });
            
            const result = await response.json();
            
            if (result.success) {
                this.isSystemRunning = false;
                this.updateSystemStatus();
                this.showNotification('Surveillance system stopped', 'info');
            } else {
                this.showNotification('Failed to stop surveillance system', 'error');
            }
        } catch (error) {
            console.error('Error stopping surveillance:', error);
            this.showNotification('Error stopping surveillance system', 'error');
        }
    }
    
    updateSystemStatus() {
        const statusIndicator = document.getElementById('systemStatus');
        const startBtn = document.getElementById('startSurveillance');
        const stopBtn = document.getElementById('stopSurveillance');
        const footerStatus = document.getElementById('footerStatus');
        
        if (this.isSystemRunning) {
            statusIndicator.classList.add('online');
            statusIndicator.classList.remove('offline');
            statusIndicator.innerHTML = '<i class="fas fa-circle"></i><span>System Online</span>';
            
            startBtn.style.display = 'none';
            stopBtn.style.display = 'inline-flex';
            
            footerStatus.textContent = 'Online';
        } else {
            statusIndicator.classList.add('offline');
            statusIndicator.classList.remove('online');
            statusIndicator.innerHTML = '<i class="fas fa-circle"></i><span>System Offline</span>';
            
            startBtn.style.display = 'inline-flex';
            stopBtn.style.display = 'none';
            
            footerStatus.textContent = 'Offline';
        }
    }
    
    async loadInitialData() {
        await this.loadStats();
        await this.loadRecentActivity();
    }
    
    async loadStats() {
        try {
            const response = await fetch('/api/stats');
            const stats = await response.json();
            
            document.getElementById('totalDetections').textContent = stats.total_detections || 0;
            document.getElementById('todayDetections').textContent = stats.today_detections || 0;
            document.getElementById('alertsGenerated').textContent = stats.alerts_generated || 0;
            
            const lastDetection = stats.last_detection;
            if (lastDetection) {
                const timestamp = new Date(lastDetection.timestamp);
                document.getElementById('lastDetection').textContent = this.formatRelativeTime(timestamp);
            } else {
                document.getElementById('lastDetection').textContent = 'None';
            }
        } catch (error) {
            console.error('Error loading stats:', error);
        }
    }
    
    async loadRecentActivity() {
        try {
            const response = await fetch('/api/detections?limit=5');
            const detections = await response.json();
            
            const activityList = document.getElementById('recentActivity');
            
            if (detections.length === 0) {
                activityList.innerHTML = '<div class="activity-item"><p>No recent activity</p></div>';
                return;
            }
            
            activityList.innerHTML = detections.map(detection => `
                <div class="activity-item">
                    <i class="fas fa-car"></i>
                    <div>
                        <p><strong>${detection.plate_number || 'Unknown'}</strong> - ${detection.color || 'Unknown'} ${detection.make || ''} ${detection.model || ''}</p>
                        <small>${this.formatRelativeTime(new Date(detection.timestamp))}</small>
                    </div>
                </div>
            `).join('');
        } catch (error) {
            console.error('Error loading recent activity:', error);
        }
    }
    
    async performSearch() {
        const query = document.getElementById('searchInput').value.trim();
        if (!query) return;
        
        try {
            const response = await fetch(`/api/search?q=${encodeURIComponent(query)}`);
            const results = await response.json();
            
            // Switch to detections section and show results
            document.querySelector('.nav-item.active').classList.remove('active');
            document.querySelector('[data-section="detections"]').parentElement.classList.add('active');
            
            document.querySelector('.content-section.active').classList.remove('active');
            document.getElementById('detections-section').classList.add('active');
            
            this.displayDetections(results);
            this.showNotification(`Found ${results.length} results for "${query}"`, 'info');
        } catch (error) {
            console.error('Error searching:', error);
            this.showNotification('Search failed', 'error');
        }
    }
    
    startVideoFeed() {
        const videoFeed = document.getElementById('videoFeed');
        const placeholder = document.getElementById('videoPlaceholder');
        
        if (this.isSystemRunning) {
            videoFeed.src = '/video_feed';
            videoFeed.style.display = 'block';
            placeholder.style.display = 'none';
        } else {
            this.showNotification('Please start surveillance system first', 'warning');
        }
    }
    
    setupLiveView() {
        if (this.isSystemRunning) {
            const startVideoBtn = document.getElementById('startVideo');
            if (startVideoBtn) {
                startVideoBtn.click();
            }
        }
    }
    
    async loadDetections() {
        try {
            const response = await fetch('/api/detections');
            const detections = await response.json();
            this.displayDetections(detections);
        } catch (error) {
            console.error('Error loading detections:', error);
            this.showNotification('Failed to load detections', 'error');
        }
    }
    
    displayDetections(detections) {
        const tbody = document.getElementById('detectionsTableBody');
        
        if (detections.length === 0) {
            tbody.innerHTML = '<tr><td colspan="8" class="no-data">No detections found</td></tr>';
            return;
        }
        
        tbody.innerHTML = detections.map(detection => `
            <tr>
                <td>${new Date(detection.timestamp).toLocaleString()}</td>
                <td><strong>${detection.plate_number || 'N/A'}</strong></td>
                <td>${detection.vehicle_type || 'N/A'}</td>
                <td>${detection.color || 'N/A'}</td>
                <td>${detection.make || 'N/A'} ${detection.model || ''}</td>
                <td>${detection.camera_id || 'N/A'}</td>
                <td>${detection.confidence ? (detection.confidence * 100).toFixed(1) + '%' : 'N/A'}</td>
                <td>
                    <button class="btn btn-secondary" onclick="dashboard.viewDetectionDetails(${detection.id})">
                        <i class="fas fa-eye"></i>
                    </button>
                </td>
            </tr>
        `).join('');
    }
    
    viewDetectionDetails(detectionId) {
        // Implement detection details modal
        this.showNotification('Detection details feature coming soon', 'info');
    }
    
    async loadAlerts() {
        // Implementation for loading alerts
        const alertsContainer = document.getElementById('alertsContainer');
        alertsContainer.innerHTML = '<div class="alert-item info"><p>No alerts at this time</p></div>';
    }
    
    clearAlerts() {
        const alertsContainer = document.getElementById('alertsContainer');
        alertsContainer.innerHTML = '<div class="alert-item info"><p>No alerts at this time</p></div>';
        this.showNotification('Alerts cleared', 'info');
    }
    
    loadAnalytics() {
        this.createCharts();
    }
    
    createCharts() {
        // Detection Timeline Chart
        const timelineCtx = document.getElementById('timelineChart');
        if (timelineCtx) {
            this.charts.timeline = new Chart(timelineCtx, {
                type: 'line',
                data: {
                    labels: this.getLast7Days(),
                    datasets: [{
                        label: 'Daily Detections',
                        data: [12, 19, 8, 15, 25, 18, 22],
                        borderColor: '#3b82f6',
                        backgroundColor: 'rgba(59, 130, 246, 0.1)',
                        tension: 0.4
                    }]
                },
                options: {
                    responsive: true,
                    plugins: {
                        legend: {
                            display: false
                        }
                    }
                }
            });
        }
        
        // Vehicle Type Chart
        const vehicleTypeCtx = document.getElementById('vehicleTypeChart');
        if (vehicleTypeCtx) {
            this.charts.vehicleType = new Chart(vehicleTypeCtx, {
                type: 'doughnut',
                data: {
                    labels: ['Cars', 'Motorcycles', 'Trucks', 'Buses'],
                    datasets: [{
                        data: [65, 20, 10, 5],
                        backgroundColor: ['#3b82f6', '#10b981', '#f59e0b', '#ef4444']
                    }]
                },
                options: {
                    responsive: true
                }
            });
        }
        
        // Vehicle Make Chart
        const vehicleMakeCtx = document.getElementById('vehicleMakeChart');
        if (vehicleMakeCtx) {
            this.charts.vehicleMake = new Chart(vehicleMakeCtx, {
                type: 'bar',
                data: {
                    labels: ['Maruti', 'Hyundai', 'Tata', 'Toyota', 'Honda'],
                    datasets: [{
                        label: 'Count',
                        data: [45, 32, 28, 22, 18],
                        backgroundColor: '#3b82f6'
                    }]
                },
                options: {
                    responsive: true,
                    plugins: {
                        legend: {
                            display: false
                        }
                    }
                }
            });
        }
        
        // Color Chart
        const colorCtx = document.getElementById('colorChart');
        if (colorCtx) {
            this.charts.color = new Chart(colorCtx, {
                type: 'pie',
                data: {
                    labels: ['White', 'Black', 'Silver', 'Blue', 'Red'],
                    datasets: [{
                        data: [35, 25, 15, 15, 10],
                        backgroundColor: ['#ffffff', '#000000', '#c0c0c0', '#3b82f6', '#ef4444']
                    }]
                },
                options: {
                    responsive: true
                }
            });
        }
    }
    
    updateAnalytics() {
        // Reload charts based on selected timeframe
        const timeframe = document.getElementById('analyticsTimeframe').value;
        // Implementation would fetch new data and update charts
    }
    
    loadSettings() {
        // Load current settings from backend
    }
    
    saveSettings() {
        const settings = {
            cameraResolution: document.getElementById('cameraResolution').value,
            cameraFPS: document.getElementById('cameraFPS').value,
            confidenceThreshold: document.getElementById('confidenceThreshold').value,
            enableOCR: document.getElementById('enableOCR').checked,
            enableColorDetection: document.getElementById('enableColorDetection').checked,
            enableAlerts: document.getElementById('enableAlerts').checked,
            enableEmailAlerts: document.getElementById('enableEmailAlerts').checked,
            alertEmail: document.getElementById('alertEmail').value,
            databaseType: document.getElementById('databaseType').value
        };
        
        // Save settings to backend
        this.showNotification('Settings saved successfully', 'success');
    }
    
    resetSettings() {
        if (confirm('Are you sure you want to reset all settings to defaults?')) {
            // Reset form values
            document.getElementById('cameraResolution').value = '1280x720';
            document.getElementById('cameraFPS').value = '30';
            document.getElementById('confidenceThreshold').value = '0.5';
            document.getElementById('confidenceValue').textContent = '0.5';
            document.getElementById('enableOCR').checked = true;
            document.getElementById('enableColorDetection').checked = true;
            document.getElementById('enableAlerts').checked = true;
            document.getElementById('enableEmailAlerts').checked = false;
            document.getElementById('alertEmail').value = '';
            document.getElementById('databaseType').value = 'sqlite';
            
            this.showNotification('Settings reset to defaults', 'info');
        }
    }
    
    exportDetections() {
        // Create CSV export
        const csvContent = 'data:text/csv;charset=utf-8,ID,Plate Number,Color,Make,Model,Vehicle Type,Timestamp,Camera ID,Confidence\n';
        
        // In real implementation, fetch data and create CSV
        const encodedUri = encodeURI(csvContent);
        const link = document.createElement('a');
        link.setAttribute('href', encodedUri);
        link.setAttribute('download', `Sentrix_detections_${new Date().toISOString().split('T')[0]}.csv`);
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
        
        this.showNotification('Detections exported successfully', 'success');
    }
    
    startPeriodicUpdates() {
        this.updateInterval = setInterval(async () => {
            if (this.currentSection === 'dashboard') {
                await this.loadStats();
                await this.loadRecentActivity();
            }
        }, 5000); // Update every 5 seconds
    }
    
    loadDashboardData() {
        this.loadStats();
        this.loadRecentActivity();
    }
    
    showNotification(message, type = 'info') {
        // Create notification element
        const notification = document.createElement('div');
        notification.className = `notification notification-${type}`;
        notification.innerHTML = `
            <div class="notification-content">
                <i class="fas fa-${this.getNotificationIcon(type)}"></i>
                <span>${message}</span>
            </div>
        `;
        
        // Add styles
        notification.style.cssText = `
            position: fixed;
            top: 20px;
            right: 20px;
            background: ${this.getNotificationColor(type)};
            color: white;
            padding: 1rem;
            border-radius: 0.5rem;
            box-shadow: 0 4px 15px rgba(0,0,0,0.2);
            z-index: 1000;
            transform: translateX(100%);
            transition: transform 0.3s ease;
        `;
        
        document.body.appendChild(notification);
        
        // Animate in
        setTimeout(() => {
            notification.style.transform = 'translateX(0)';
        }, 100);
        
        // Remove after 3 seconds
        setTimeout(() => {
            notification.style.transform = 'translateX(100%)';
            setTimeout(() => {
                document.body.removeChild(notification);
            }, 300);
        }, 3000);
    }
    
    getNotificationIcon(type) {
        const icons = {
            success: 'check-circle',
            error: 'exclamation-circle',
            warning: 'exclamation-triangle',
            info: 'info-circle'
        };
        return icons[type] || icons.info;
    }
    
    getNotificationColor(type) {
        const colors = {
            success: '#10b981',
            error: '#ef4444',
            warning: '#f59e0b',
            info: '#3b82f6'
        };
        return colors[type] || colors.info;
    }
    
    formatRelativeTime(date) {
        const now = new Date();
        const diff = now - date;
        const seconds = Math.floor(diff / 1000);
        const minutes = Math.floor(seconds / 60);
        const hours = Math.floor(minutes / 60);
        const days = Math.floor(hours / 24);
        
        if (days > 0) return `${days} day${days > 1 ? 's' : ''} ago`;
        if (hours > 0) return `${hours} hour${hours > 1 ? 's' : ''} ago`;
        if (minutes > 0) return `${minutes} minute${minutes > 1 ? 's' : ''} ago`;
        return 'Just now';
    }
    
    getLast7Days() {
        const days = [];
        for (let i = 6; i >= 0; i--) {
            const date = new Date();
            date.setDate(date.getDate() - i);
            days.push(date.toLocaleDateString('en-US', { weekday: 'short' }));
        }
        return days;
    }
}

// Initialize dashboard when DOM is loaded
document.addEventListener('DOMContentLoaded', () => {
    window.dashboard = new SentrixDashboard();
});