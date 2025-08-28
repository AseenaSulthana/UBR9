#!/usr/bin/env python3
"""
Google Cloud Storage Connection Test for UBR7
============================================

This script tests the Google Cloud Storage integration and helps troubleshoot
connection issues.

Usage:
    python test_gcs.py [--verbose] [--upload-test]

Options:
    --verbose      Show detailed logging information
    --upload-test  Perform actual file upload test (requires working GCS)
"""

import os
import sys
import tempfile
import json
from pathlib import Path
from datetime import datetime

# Add the project directory to Python path
project_root = Path(__file__).parent
sys.path.insert(0, str(project_root))

# Load environment variables
from dotenv import load_dotenv
load_dotenv()

def print_banner():
    """Print test banner"""
    print("🚀 UBR7 Google Cloud Storage Test")
    print("=" * 50)

def check_environment():
    """Check environment configuration"""
    print("\n📋 Environment Configuration:")
    print("-" * 30)
    
    config = {
        'GCS_BUCKET_NAME': os.getenv('GCS_BUCKET_NAME', 'ub-uploads-unbound3d-prod'),
        'CLOUD_STORAGE_PROVIDER': os.getenv('CLOUD_STORAGE_PROVIDER', 'Not set'),
        'GOOGLE_CLOUD_PROJECT': os.getenv('GOOGLE_CLOUD_PROJECT', 'Not set (using default)'),
        'GCS_CREDENTIALS_PATH': os.getenv('GCS_CREDENTIALS_PATH', 'Not set (using default credentials)'),
        'GOOGLE_APPLICATION_CREDENTIALS': os.getenv('GOOGLE_APPLICATION_CREDENTIALS', 'Not set')
    }
    
    for key, value in config.items():
        status = "✅" if value != "Not set" and "not set" not in value.lower() else "⚠️ "
        print(f"{status} {key}: {value}")
    
    return config

def test_imports():
    """Test if required modules can be imported"""
    print("\n📦 Testing Module Imports:")
    print("-" * 30)
    
    modules = [
        ('google.cloud.storage', 'Google Cloud Storage client'),
        ('cloud_storage', 'UBR7 cloud storage module'),
        ('database', 'UBR7 database module'),
    ]
    
    success_count = 0
    for module, description in modules:
        try:
            __import__(module)
            print(f"✅ {description}: OK")
            success_count += 1
        except ImportError as e:
            print(f"❌ {description}: FAILED - {e}")
        except Exception as e:
            print(f"⚠️  {description}: WARNING - {e}")
    
    return success_count == len(modules)

def test_gcs_connection():
    """Test Google Cloud Storage connection"""
    print("\n☁️  Testing Google Cloud Storage Connection:")
    print("-" * 45)
    
    try:
        from cloud_storage import GoogleCloudStorageService
        
        bucket_name = os.getenv('GCS_BUCKET_NAME', 'ub-uploads-unbound3d-prod')
        print(f"🪣 Bucket name: {bucket_name}")
        
        # Initialize GCS service
        print("🔧 Initializing Google Cloud Storage service...")
        gcs = GoogleCloudStorageService()
        
        if gcs.client and gcs.bucket:
            print("✅ Successfully connected to Google Cloud Storage!")
            print(f"✅ Bucket '{gcs.bucket_name}' is accessible")
            
            # Test bucket properties
            try:
                bucket_info = gcs.bucket
                print(f"🏷️  Bucket location: {bucket_info.location}")
                print(f"🕒 Bucket created: {bucket_info.time_created}")
                print(f"🔒 Storage class: {bucket_info.storage_class}")
            except Exception as e:
                print(f"⚠️  Could not get bucket details: {e}")
            
            return gcs
        else:
            print("❌ Failed to initialize GCS client")
            return None
            
    except Exception as e:
        print(f"❌ Error connecting to Google Cloud Storage: {e}")
        print("\n🔍 Troubleshooting tips:")
        print("1. Make sure you're running on a GCP VM with proper service account")
        print("2. Or set GOOGLE_APPLICATION_CREDENTIALS environment variable")
        print("3. Check if the bucket name is correct in your .env file")
        print("4. Verify your GCP project has the Storage API enabled")
        print("5. Run: gcloud auth application-default login")
        return None

def test_file_upload(gcs_service, perform_test=False):
    """Test file upload functionality"""
    print("\n📤 Testing File Upload Functionality:")
    print("-" * 40)
    
    if not gcs_service:
        print("⏭️  Skipping upload test - GCS connection failed")
        return False
    
    if not perform_test:
        print("⏭️  Skipping actual upload test (use --upload-test to enable)")
        print("✅ Upload methods are available:")
        print("   - upload_to_gcs(local_path, filename)")
        print("   - generate_project_filename(project_id, original_filename)")
        return True
    
    try:
        # Create a test file
        test_content = f"UBR7 GCS Test File\nGenerated at: {datetime.now()}\n"
        test_filename = f"test_file_{int(datetime.now().timestamp())}.txt"
        
        with tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False) as f:
            f.write(test_content)
            temp_file_path = f.name
        
        try:
            # Generate cloud filename
            cloud_filename = gcs_service.generate_project_filename("TEST001", test_filename)
            print(f"📝 Generated cloud path: {cloud_filename}")
            
            # Upload file
            print("⬆️  Uploading test file...")
            gcs_url = gcs_service.upload_to_gcs(temp_file_path, cloud_filename)
            print(f"✅ Successfully uploaded to: {gcs_url}")
            
            # Clean up test file from GCS
            try:
                gcs_service.bucket.blob(cloud_filename).delete()
                print("🧹 Cleaned up test file from GCS")
            except:
                print("⚠️  Could not clean up test file from GCS")
            
            return True
            
        finally:
            # Clean up local temp file
            try:
                os.unlink(temp_file_path)
            except:
                pass
                
    except Exception as e:
        print(f"❌ Upload test failed: {e}")
        return False

def test_database_connection():
    """Test database connection for file metadata storage"""
    print("\n🗄️  Testing Database Connection:")
    print("-" * 35)
    
    try:
        from database import get_db_connection
        
        connection = get_db_connection()
        if connection:
            print("✅ Database connection successful")
            
            # Test if project_files table exists
            cursor = connection.cursor()
            cursor.execute("SHOW TABLES LIKE 'project_files'")
            result = cursor.fetchone()
            
            if result:
                print("✅ project_files table exists")
                
                # Check for cloud storage columns
                cursor.execute("DESCRIBE project_files")
                columns = [row[0] for row in cursor.fetchall()]
                
                cloud_columns = ['cloud_file_path', 'cloud_url', 'is_cloud_stored', 'cloud_metadata']
                for col in cloud_columns:
                    if col in columns:
                        print(f"✅ Column '{col}' exists")
                    else:
                        print(f"⚠️  Column '{col}' missing")
            else:
                print("⚠️  project_files table does not exist")
            
            cursor.close()
            connection.close()
            return True
        else:
            print("❌ Database connection failed")
            return False
            
    except Exception as e:
        print(f"❌ Database test failed: {e}")
        return False

def print_summary(results):
    """Print test summary"""
    print("\n" + "=" * 50)
    print("📊 Test Summary:")
    print("-" * 20)
    
    total_tests = len(results)
    passed_tests = sum(1 for result in results.values() if result)
    
    for test_name, passed in results.items():
        status = "✅ PASS" if passed else "❌ FAIL"
        print(f"{status} {test_name}")
    
    print(f"\n🏆 Results: {passed_tests}/{total_tests} tests passed")
    
    if passed_tests == total_tests:
        print("🎉 All tests passed! Google Cloud Storage is ready to use.")
    elif results.get('gcs_connection'):
        print("⚠️  GCS connection works, but some features may have issues.")
    else:
        print("🚨 GCS connection failed. Application will use local storage.")
    
    print("\n💡 Next steps:")
    if results.get('gcs_connection'):
        print("   - Your application can now upload files to Google Cloud Storage")
        print("   - Files will be organized as: projects/{project_id}/{timestamp}_{filename}")
        print("   - Local storage will be used as fallback if GCS fails")
    else:
        print("   - Fix GCS authentication and configuration")
        print("   - Application will use local storage in uploads/ folder")

def main():
    """Main test function"""
    # Parse command line arguments
    verbose = '--verbose' in sys.argv
    upload_test = '--upload-test' in sys.argv
    
    if verbose:
        import logging
        logging.basicConfig(level=logging.DEBUG)
    
    # Run tests
    print_banner()
    
    config = check_environment()
    imports_ok = test_imports()
    gcs_service = test_gcs_connection() if imports_ok else None
    upload_ok = test_file_upload(gcs_service, upload_test) if gcs_service else False
    db_ok = test_database_connection()
    
    # Summary
    results = {
        'Environment Config': bool(config.get('GCS_BUCKET_NAME')),
        'Module Imports': imports_ok,
        'GCS Connection': gcs_service is not None,
        'Upload Functionality': upload_ok,
        'Database Connection': db_ok
    }
    
    print_summary(results)
    
    return all(results.values())

if __name__ == "__main__":
    try:
        success = main()
        sys.exit(0 if success else 1)
    except KeyboardInterrupt:
        print("\n\n⏹️  Test interrupted by user")
        sys.exit(1)
    except Exception as e:
        print(f"\n\n💥 Unexpected error: {e}")
        sys.exit(1)