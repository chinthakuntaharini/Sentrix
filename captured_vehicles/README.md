# 📸 Vehicle Captures Directory

This directory will contain all captured vehicle images when Sentrix is running.

## 📁 Directory Structure

```
captured_vehicles/
├── YYYYMMDD/                     # Date-based folders
│   ├── all_vehicles/             # Every detected vehicle
│   │   ├── 20260813_143052_456_car_v1_abc123_PLATE_ABC123.jpg
│   │   ├── 20260813_143052_456_car_v1_abc123_PLATE_ABC123_info.txt
│   │   ├── 20260813_143103_789_motorcycle_v1_def456_NOPLATE.jpg
│   │   └── 20260813_143103_789_motorcycle_v1_def456_NOPLATE_info.txt
│   ├── with_plates/              # Vehicles with readable plates
│   │   ├── 20260813_143052_ABC123_car_conf1_abc123.jpg
│   │   └── 20260813_143052_ABC123_car_conf1_abc123_info.txt
│   └── no_plates/                # Vehicles without plates
│       ├── 20260813_143103_motorcycle_noplate_def456.jpg
│       └── 20260813_143103_motorcycle_noplate_def456_info.txt
└── YYYYMMDD_HHMMSS/              # Timestamped session folders
    └── (same structure as above)
```

## 📋 File Naming Convention

### Image Files
- **Format**: `YYYYMMDD_HHMMSS_mmm_[type]_v[conf]_[id]_[PLATE_info].jpg`
- **Example**: `20260813_143052_456_car_v1_abc123_PLATE_ABC123.jpg`

### Metadata Files  
- **Basic**: `[image_name]_info.txt` - Human-readable metadata
- **Enhanced**: `[image_name]_aws_enhanced.json` - AWS analysis (if enabled)

## 🎯 Capture Behavior

### **Every Vehicle is Captured**
- License plate detection is NOT required for capture
- Plate detection adds "bonus" information when available
- All vehicles are saved regardless of plate visibility

### **Smart Tracking**
- Prevents duplicate captures of the same vehicle
- Tracks vehicles across multiple frames
- Captures the best quality image for each vehicle

### **Metadata Included**
- Vehicle type (car, motorcycle, truck, bus)
- Confidence scores
- Bounding box coordinates  
- OCR method used
- Timestamp information
- AWS enhancement (if enabled)

## ☁️ AWS Enhanced Processing

When AWS processing is enabled, additional files are created:

### **Enhanced JSON Files**
```json
{
  "vehicle_id": "abc123",
  "plate_number": "ABC123", 
  "aws_enhanced": {
    "s3_url": "https://bucket.s3.amazonaws.com/key",
    "rekognition_colors": ["red", "dark_red"],
    "rekognition_labels": ["Sedan", "Toyota"],
    "privacy_flags": {"faces_detected": 0}
  }
}
```

### **Cloud Backup**
- Images automatically uploaded to AWS S3
- Metadata stored in DynamoDB for fast queries
- Enhanced analysis with Rekognition

## 🛠️ Processing Existing Images

### **Reprocess with AWS**
```bash
python process_existing_vehicles.py reprocess
```

### **Query by Date**
```bash  
python process_existing_vehicles.py query --date 2026-08-13
```

### **Generate Reports**
```bash
python process_existing_vehicles.py report --output report.json
```

## 🔒 Privacy & Security

### **Privacy Protection**
- Face detection alerts when people are in images
- Content moderation for inappropriate material
- Configurable retention policies

### **Data Location**
- **Primary**: Local storage (this directory)
- **Backup**: AWS S3 (if enabled) 
- **Metadata**: Local files + DynamoDB (if enabled)

---

**📝 Note**: This directory starts empty. Captured images will appear here when you start vehicle detection in Sentrix.