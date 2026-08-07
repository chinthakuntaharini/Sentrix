# Sentrix Deployment Guide

This guide covers various deployment options for the Sentrix AI-Powered Vehicle Surveillance System.

## Table of Contents

1. [Local Development Setup](#local-development-setup)
2. [Production Deployment](#production-deployment)
3. [Docker Deployment](#docker-deployment)
4. [Cloud Deployment](#cloud-deployment)
5. [Hardware Requirements](#hardware-requirements)
6. [Security Considerations](#security-considerations)
7. [Performance Tuning](#performance-tuning)
8. [Troubleshooting](#troubleshooting)

## Local Development Setup

### Windows

1. **Install Prerequisites**
   ```cmd
   # Install Python 3.8+ from https://python.org
   # Install Git from https://git-scm.com
   # Install Visual Studio Build Tools (for some packages)
   ```

2. **Run Installation Script**
   ```cmd
   install.bat
   ```

3. **Start Development Server**
   ```cmd
   start.bat
   ```

### Linux/macOS

1. **Run Installation Script**
   ```bash
   chmod +x install.sh
   ./install.sh
   ```

2. **Start Development Server**
   ```bash
   source venv/bin/activate
   python app.py
   ```

## Production Deployment

### System Service (Linux)

1. **Install Sentrix**
   ```bash
   ./install.sh
   ```

2. **Configure Service**
   ```bash
   sudo systemctl enable Sentrix
   sudo systemctl start Sentrix
   ```

3. **Check Status**
   ```bash
   sudo systemctl status Sentrix
   ```

### Reverse Proxy Setup (Nginx)

```nginx
server {
    listen 80;
    server_name your-domain.com;

    location / {
        proxy_pass http://localhost:5000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }

    location /video_feed {
        proxy_pass http://localhost:5000/video_feed;
        proxy_buffering off;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
```

### HTTPS with Let's Encrypt

```bash
# Install certbot
sudo apt install certbot python3-certbot-nginx

# Get certificate
sudo certbot --nginx -d your-domain.com

# Auto-renewal
sudo crontab -e
# Add: 0 12 * * * /usr/bin/certbot renew --quiet
```

## Docker Deployment

### Basic Docker Setup

1. **Build Image**
   ```bash
   docker build -t Sentrix:latest .
   ```

2. **Run Container**
   ```bash
   docker run -d \
     --name Sentrix \
     -p 5000:5000 \
     --device=/dev/video0:/dev/video0 \
     -v $(pwd)/data:/app/data \
     Sentrix:latest
   ```

### Docker Compose

1. **Start Services**
   ```bash
   docker-compose up -d
   ```

2. **View Logs**
   ```bash
   docker-compose logs -f Sentrix-app
   ```

3. **Scale Services**
   ```bash
   docker-compose up -d --scale Sentrix-app=3
   ```

## Cloud Deployment

### AWS EC2

1. **Launch EC2 Instance**
   - Instance Type: t3.medium or larger
   - AMI: Ubuntu 20.04 LTS
   - Security Groups: Allow ports 22, 80, 443, 5000

2. **Install Sentrix**
   ```bash
   ssh ubuntu@your-instance-ip
   git clone https://github.com/your-repo/Sentrix.git
   cd Sentrix
   ./install.sh
   ```

3. **Configure Environment**
   ```bash
   nano .env
   # Set production configurations
   ```

### AWS ECS (Fargate)

```json
{
  "family": "Sentrix-task",
  "networkMode": "awsvpc",
  "requiresCompatibilities": ["FARGATE"],
  "cpu": "1024",
  "memory": "2048",
  "executionRoleArn": "arn:aws:iam::account:role/ecsTaskExecutionRole",
  "containerDefinitions": [
    {
      "name": "Sentrix",
      "image": "your-account.dkr.ecr.region.amazonaws.com/Sentrix:latest",
      "portMappings": [
        {
          "containerPort": 5000,
          "protocol": "tcp"
        }
      ],
      "environment": [
        {
          "name": "DATABASE_TYPE",
          "value": "dynamodb"
        }
      ]
    }
  ]
}
```

### Google Cloud Platform

1. **Cloud Run Deployment**
   ```bash
   gcloud builds submit --tag gcr.io/PROJECT-ID/Sentrix
   gcloud run deploy --image gcr.io/PROJECT-ID/Sentrix --platform managed
   ```

2. **GKE Deployment**
   ```yaml
   apiVersion: apps/v1
   kind: Deployment
   metadata:
     name: Sentrix
   spec:
     replicas: 3
     selector:
       matchLabels:
         app: Sentrix
     template:
       metadata:
         labels:
           app: Sentrix
       spec:
         containers:
         - name: Sentrix
           image: gcr.io/PROJECT-ID/Sentrix:latest
           ports:
           - containerPort: 5000
   ```

## Hardware Requirements

### Minimum Requirements
- **CPU**: Dual-core 2.0 GHz
- **RAM**: 4 GB
- **Storage**: 20 GB available space
- **Camera**: USB webcam or IP camera with RTSP
- **Network**: 10 Mbps for basic operation

### Recommended Requirements
- **CPU**: Quad-core 2.5 GHz (Intel i5/AMD Ryzen 5 or better)
- **RAM**: 8 GB or more
- **Storage**: 50 GB SSD
- **GPU**: NVIDIA GTX 1060 or better (for GPU acceleration)
- **Camera**: Full HD (1080p) IP camera
- **Network**: 50 Mbps for multiple cameras

### Enterprise Requirements
- **CPU**: 8+ cores (Intel Xeon/AMD EPYC)
- **RAM**: 16 GB or more
- **Storage**: 100 GB+ SSD with backup
- **GPU**: NVIDIA RTX series with 8GB+ VRAM
- **Network**: Gigabit Ethernet
- **Redundancy**: Multiple servers, load balancer

## Security Considerations

### Network Security
```bash
# Firewall configuration (UFW)
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow ssh
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
```

### Application Security
- Use strong secret keys in production
- Enable HTTPS with valid certificates
- Implement user authentication
- Regular security updates
- Database encryption at rest
- Secure camera credentials

### Environment Configuration
```env
# Production .env example
FLASK_ENV=production
SECRET_KEY=your-very-long-random-secret-key
DATABASE_TYPE=mongodb
MONGODB_URL=mongodb://user:pass@cluster.mongodb.net/Sentrix?ssl=true
ENABLE_EMAIL_ALERTS=True
SMTP_USERNAME=alerts@company.com
SMTP_PASSWORD=app-specific-password
```

## Performance Tuning

### Application Optimization
```python
# config.py - Production settings
class ProductionConfig(Config):
    DEBUG = False
    CONFIDENCE_THRESHOLD = 0.7  # Higher threshold
    MAX_WORKERS = 8  # Match CPU cores
    DETECTION_QUEUE_SIZE = 200
    FRAME_BUFFER_SIZE = 3  # Reduce memory usage
```

### Database Optimization
```javascript
// MongoDB indexes
db.detections.createIndex({ "timestamp": -1 })
db.detections.createIndex({ "plate_number": 1 })
db.detections.createIndex({ "camera_id": 1, "timestamp": -1 })
```

### System Optimization
```bash
# Increase file limits
echo "* soft nofile 65535" >> /etc/security/limits.conf
echo "* hard nofile 65535" >> /etc/security/limits.conf

# Optimize kernel parameters
echo "net.core.rmem_max = 134217728" >> /etc/sysctl.conf
echo "net.core.wmem_max = 134217728" >> /etc/sysctl.conf
sysctl -p
```

## Troubleshooting

### Common Issues

**Camera Not Detected**
```bash
# Check available cameras
ls /dev/video*
# Test camera
ffmpeg -f v4l2 -list_formats all -i /dev/video0
```

**High CPU Usage**
- Lower detection confidence threshold
- Reduce frame rate
- Use smaller model (yolov8n instead of yolov8s)
- Enable GPU acceleration

**Memory Issues**
- Reduce frame buffer size
- Clear old detection data
- Optimize database queries
- Use swap file if needed

**Network Connectivity**
```bash
# Test RTSP stream
ffplay rtsp://camera-ip/stream
# Check ports
netstat -tlnp | grep 5000
```

### Log Analysis
```bash
# View application logs
tail -f logs/Sentrix.log

# System logs
journalctl -u Sentrix -f

# Docker logs
docker logs -f Sentrix
```

### Performance Monitoring
```bash
# System resources
htop
iotop
nethogs

# Application metrics
curl http://localhost:5000/api/stats
```

## Monitoring and Maintenance

### Health Checks
```bash
# Simple health check script
#!/bin/bash
response=$(curl -s -o /dev/null -w "%{http_code}" http://localhost:5000/)
if [ $response != "200" ]; then
    systemctl restart Sentrix
    echo "Sentrix restarted due to health check failure"
fi
```

### Backup Strategy
```bash
# Database backup
mongodump --uri="mongodb://localhost:27017/Sentrix" --out=backup/$(date +%Y%m%d)

# Configuration backup
tar -czf backup/config_$(date +%Y%m%d).tar.gz .env config/

# Automated backup cron
0 2 * * * /path/to/backup_script.sh
```

### Updates
```bash
# Application updates
git pull origin main
pip install -r requirements.txt
systemctl restart Sentrix

# System updates
sudo apt update && sudo apt upgrade -y
```

## Support and Documentation

- **GitHub Issues**: Report bugs and feature requests
- **Documentation**: Detailed API and configuration docs
- **Community**: Join our Discord/Slack for support
- **Enterprise Support**: Contact for commercial licensing

For additional help, please refer to the main README.md or create an issue on GitHub.