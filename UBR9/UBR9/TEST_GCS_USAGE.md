# Google Cloud Storage Test Script Usage

## Overview
The `test_gcs.py` script provides comprehensive testing for Google Cloud Storage integration in the UBR7 application.

## Usage

### Basic Test (Recommended)
```bash
python test_gcs.py
```
This runs all tests except the actual file upload test.

### Verbose Mode
```bash
python test_gcs.py --verbose
```
Shows detailed logging information during the test.

### Full Test with File Upload
```bash
python test_gcs.py --upload-test
```
⚠️ **Warning**: Only use this when GCS is properly configured, as it will attempt to upload and delete a test file.

### Combined Options
```bash
python test_gcs.py --verbose --upload-test
```

## What the Script Tests

1. **📋 Environment Configuration**
   - Checks if GCS environment variables are set
   - Validates bucket name and credentials path

2. **📦 Module Imports**
   - Tests if all required Python modules can be imported
   - Validates Google Cloud Storage client availability

3. **☁️ GCS Connection**
   - Tests connection to Google Cloud Storage
   - Validates bucket access permissions
   - Shows bucket metadata (location, storage class, etc.)

4. **📤 Upload Functionality** (Optional)
   - Creates a temporary test file
   - Uploads it to GCS using the application's upload logic
   - Cleans up the test file automatically

5. **🗄️ Database Connection**
   - Tests database connectivity
   - Verifies that required tables exist
   - Checks for cloud storage columns in project_files table

## Expected Results

### ✅ Success (All tests pass)
- GCS is properly configured and ready to use
- Files will be uploaded to cloud storage
- Local storage serves as backup

### ⚠️ Partial Success (GCS connection fails)
- Application will work but use local storage only
- Files saved in `uploads/` folder
- No cloud backup

### ❌ Failure (Multiple tests fail)
- Check database connection
- Verify Python dependencies
- Review environment configuration

## Troubleshooting Common Issues

### "No module named..." errors
```bash
pip install -r requirements.txt
```

### GCS Authentication errors
1. **For development**: `gcloud auth application-default login`
2. **For production**: Set service account key in `GOOGLE_APPLICATION_CREDENTIALS`
3. **For GCP VM**: Ensure VM has proper service account attached

### Database connection errors
- Check database credentials in `database.py`
- Ensure MySQL/MariaDB is running
- Verify database user permissions

## Exit Codes
- `0`: All tests passed
- `1`: Some tests failed or error occurred
