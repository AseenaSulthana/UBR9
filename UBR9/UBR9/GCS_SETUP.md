# Google Cloud Storage Integration for UBR7

This document explains how to set up Google Cloud Storage integration for your UBR7 application.

## Overview

The application now supports dual storage:
- **Primary**: Google Cloud Storage (when configured)
- **Fallback**: Local storage (in `uploads/` folder)

Files are always saved locally first, then uploaded to GCS if available. This ensures file processing (dimension extraction) works reliably.

## Setup Instructions

### 1. Install Dependencies

The required packages are already in `requirements.txt`:
```
google-cloud-storage==2.10.0
```

### 2. Environment Configuration

Create a `.env` file (copy from `.env.example`):
```bash
cp .env.example .env
```

Edit `.env` and set:
```
GCS_BUCKET_NAME=ub-uploads-unbound3d-prod
CLOUD_STORAGE_PROVIDER=gcp
```

### 3. Google Cloud Authentication

Choose one of these methods:

#### Option A: Service Account Key (Recommended for development)
1. Go to [Google Cloud Console](https://console.cloud.google.com)
2. Navigate to IAM & Admin > Service Accounts
3. Create a new service account or use existing one
4. Download the JSON key file
5. Set the path in your `.env`:
```
GCS_CREDENTIALS_PATH=/path/to/your/credentials.json
```

#### Option B: VM Service Account (Recommended for production)
If running on Google Cloud Platform:
1. Create a VM with proper service account
2. Grant Storage Admin permissions to the service account
3. No additional configuration needed

#### Option C: Application Default Credentials
```bash
gcloud auth application-default login
```

### 4. Create GCS Bucket

```bash
# Create bucket
gsutil mb gs://ub-uploads-unbound3d-prod

# Set appropriate permissions
gsutil iam ch serviceAccount:YOUR-SERVICE-ACCOUNT@YOUR-PROJECT.iam.gserviceaccount.com:objectAdmin gs://ub-uploads-unbound3d-prod
```

### 5. Test the Connection

Run the test script:
```bash
python test_gcs.py
```

You should see:
```
✅ Successfully connected to Google Cloud Storage!
✅ Bucket 'ub-uploads-unbound3d-prod' is accessible
```

## File Organization

Files are organized in GCS as:
```
projects/{project_id}/{timestamp}_{original_filename}
```

Example:
```
projects/PRJ2025001/20250826_143052_model.stl
```

## Database Schema

The `project_files` table tracks both local and cloud storage:

- `file_path`: Cloud path (for GCS) or local path (for local storage)
- `cloud_file_path`: GCS object name
- `cloud_url`: GCS URL (gs://bucket/path)
- `is_cloud_stored`: Boolean flag
- `cloud_metadata`: JSON with provider, bucket, timestamp info

## How It Works

1. **File Upload Process**:
   - File is saved locally to `uploads/` folder
   - File dimensions and metadata are extracted
   - If GCS is available, file is uploaded to cloud storage
   - Database is updated with storage location info
   - Local file can optionally be deleted after successful cloud upload

2. **File Access**:
   - Local files: Served directly from `uploads/` folder
   - Cloud files: Generate signed URLs for secure access

3. **Fallback Mechanism**:
   - If GCS fails or is unavailable, files remain in local storage
   - Application continues to function normally

## Testing

- **Local Development**: Files will be stored locally unless GCS credentials are configured
- **Production**: Configure GCS credentials for cloud storage

## Troubleshooting

1. **"No module named" errors**: Install missing dependencies with pip
2. **Authentication errors**: Check your GCS credentials setup
3. **Bucket access errors**: Verify bucket name and permissions
4. **Permission errors**: Ensure service account has Storage Admin role

## Security Notes

- Keep GCS credentials secure and never commit them to version control
- Use service accounts with minimal required permissions
- Consider setting up bucket lifecycle policies for automatic cleanup
- Use signed URLs for secure file access instead of public URLs

## Monitoring

The application logs all GCS operations:
- Successful uploads
- Failed uploads (with fallback to local)
- Authentication issues

Check application logs to monitor GCS usage and troubleshoot issues.
