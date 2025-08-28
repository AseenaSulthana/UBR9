import os
import logging
from datetime import datetime, timedelta
import uuid
import json
from google.cloud import storage
from database import GCS_BUCKET_NAME, GCS_CREDENTIALS_PATH, GOOGLE_CLOUD_PROJECT

logger = logging.getLogger(__name__)

# Default bucket name if not set in environment
DEFAULT_BUCKET_NAME = "ub-uploads-unbound3d-prod"

class GoogleCloudStorageService:
    def __init__(self):
        self.provider = 'gcp'
        self.bucket_name = GCS_BUCKET_NAME or os.getenv("GCS_BUCKET_NAME", DEFAULT_BUCKET_NAME)
        self.client = None
        self.bucket = None
        self._initialize_client()
    
    def _initialize_client(self):
        """Initialize Google Cloud Storage client with better error handling"""
        try:
            # Set credentials path if provided
            if GCS_CREDENTIALS_PATH and os.path.exists(GCS_CREDENTIALS_PATH):
                os.environ['GOOGLE_APPLICATION_CREDENTIALS'] = GCS_CREDENTIALS_PATH
            
            # Initialize client - will use VM's service account if running on GCP
            if GOOGLE_CLOUD_PROJECT:
                self.client = storage.Client(project=GOOGLE_CLOUD_PROJECT)
            else:
                self.client = storage.Client()  # Uses default credentials
                
            self.bucket = self.client.bucket(self.bucket_name)
            
            # Test bucket access by checking if it exists
            try:
                self.bucket.exists()
                logger.info(f"Successfully initialized Google Cloud Storage client for bucket: {self.bucket_name}")
            except Exception as bucket_error:
                logger.error(f"Cannot access bucket {self.bucket_name}: {bucket_error}")
                raise Exception(f"Cannot access bucket {self.bucket_name}: {bucket_error}")
            
        except Exception as e:
            logger.error(f"Failed to initialize Google Cloud Storage client: {e}")
            self.client = None
            self.bucket = None
            raise
    
    def upload_to_gcs(self, local_path, filename):
        """Simple upload function that uploads a local file to GCS"""
        try:
            if not self.client or not self.bucket:
                raise Exception("GCS client not initialized")
            
            blob = self.bucket.blob(filename)
            blob.upload_from_filename(local_path)
            
            logger.info(f"Successfully uploaded {local_path} to gs://{self.bucket_name}/{filename}")
            return f"gs://{self.bucket_name}/{filename}"
            
        except Exception as e:
            logger.error(f"Error uploading {local_path} to GCS: {e}")
            raise
    
    def generate_project_filename(self, project_id, original_filename):
        """Generate organized filename for project files"""
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        return f"projects/{project_id}/{timestamp}_{original_filename}"
    
    def upload_file(self, file_obj, user_id, project_id, original_filename):
        """Upload file to Google Cloud Storage"""
        try:
            file_path = self.generate_file_path(user_id, project_id, original_filename)
            blob = self.bucket.blob(file_path)
            
            # Reset file pointer to beginning
            file_obj.seek(0)
            
            # Get file size
            file_obj.seek(0, 2)  # Go to end
            file_size = file_obj.tell()
            file_obj.seek(0)  # Reset to beginning
            
            # Set content type
            content_type = self._get_content_type(original_filename)
            
            # Upload file
            blob.upload_from_file(file_obj, content_type=content_type)
            
            # Set metadata
            blob.metadata = {
                'original_filename': original_filename,
                'upload_timestamp': datetime.now().isoformat(),
                'user_id': str(user_id),
                'project_id': str(project_id),
                'file_size': str(file_size)
            }
            blob.patch()
            
            # Generate public URL (note: bucket should be private, use signed URLs for access)
            url = f"gs://{self.bucket_name}/{file_path}"
            
            logger.info(f"Successfully uploaded file {original_filename} to {file_path}")
            
            return {
                'file_path': file_path,
                'url': url,
                'provider': 'gcp',
                'bucket': self.bucket_name,
                'file_size': file_size
            }
            
        except Exception as e:
            logger.error(f"Error uploading file {original_filename}: {e}")
            raise
    
    def delete_file(self, file_path):
        """Delete file from Google Cloud Storage"""
        try:
            blob = self.bucket.blob(file_path)
            
            if blob.exists():
                blob.delete()
                logger.info(f"Successfully deleted file: {file_path}")
                return True
            else:
                logger.warning(f"File not found for deletion: {file_path}")
                return False
                
        except Exception as e:
            logger.error(f"Error deleting file {file_path}: {e}")
            return False
    
    def generate_download_url(self, file_path, expiration=3600):
        """Generate temporary signed URL for file download"""
        try:
            blob = self.bucket.blob(file_path)
            
            if not blob.exists():
                logger.error(f"File not found: {file_path}")
                return None
            
            # Generate signed URL
            url = blob.generate_signed_url(
                version="v4",
                expiration=datetime.utcnow() + timedelta(seconds=expiration),
                method="GET"
            )
            
            logger.info(f"Generated download URL for {file_path}, expires in {expiration} seconds")
            return url
            
        except Exception as e:
            logger.error(f"Error generating download URL for {file_path}: {e}")
            return None
    
    def get_file_info(self, file_path):
        """Get file metadata from cloud storage"""
        try:
            blob = self.bucket.blob(file_path)
            
            if not blob.exists():
                return None
            
            # Reload to get latest metadata
            blob.reload()
            
            return {
                'name': blob.name,
                'size': blob.size,
                'created': blob.time_created,
                'updated': blob.updated,
                'content_type': blob.content_type,
                'metadata': blob.metadata or {}
            }
            
        except Exception as e:
            logger.error(f"Error getting file info for {file_path}: {e}")
            return None
    
    def file_exists(self, file_path):
        """Check if file exists in cloud storage"""
        try:
            blob = self.bucket.blob(file_path)
            return blob.exists()
        except Exception as e:
            logger.error(f"Error checking file existence for {file_path}: {e}")
            return False
    
    def _get_content_type(self, filename):
        """Get content type based on file extension"""
        if not filename or '.' not in filename:
            return 'application/octet-stream'
            
        extension = filename.rsplit('.', 1)[1].lower()
        content_types = {
            'stl': 'model/stl',
            'stp': 'application/step',
            'step': 'application/step',
            'obj': 'model/obj',
            'ply': 'application/ply',
            '3mf': 'model/3mf',
            'zip': 'application/zip',
            'rar': 'application/x-rar-compressed'
        }
        return content_types.get(extension, 'application/octet-stream')


# Initialize global instance
try:
    cloud_storage = GoogleCloudStorageService()
    logger.info("Cloud storage service initialized successfully")
except Exception as e:
    logger.error(f"Failed to initialize cloud storage service: {e}")
    cloud_storage = None


# --- New function: Save file to GCS and metadata to MySQL ---
import mysql.connector

def save_file_and_metadata(file_obj, original_filename, user_id, project_id, extra_metadata=None):
    """
    Upload file to Google Cloud Storage and save metadata to MySQL.
    Returns the file metadata dict if successful, else raises Exception.
    """
    if not cloud_storage:
        raise Exception("Cloud storage is not initialized")
    # Upload file to GCS
    upload_result = cloud_storage.upload_file(file_obj, user_id, project_id, original_filename)
    file_path = upload_result['file_path']
    file_size = upload_result['file_size']
    bucket = upload_result['bucket']
    provider = upload_result['provider']
    url = upload_result['url']

    # Save metadata to MySQL
    from database import get_db_connection
    connection = get_db_connection()
    if not connection:
        raise Exception("Database connection failed")
    cursor = connection.cursor()
    try:
        # You may want to adjust the table/columns as per your schema
        cursor.execute('''
            INSERT INTO project_files (project_id, filename, file_path, file_size, file_type, is_cloud_stored, cloud_file_path, cloud_metadata, uploaded_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, NOW())
        ''', (
            project_id,
            original_filename,
            url,
            file_size,
            original_filename.rsplit('.', 1)[-1].lower() if '.' in original_filename else '',
            True,
            file_path,
            json.dumps({
                'bucket': bucket,
                'provider': provider,
                'gcs_url': url,
                **(extra_metadata or {})
            })
        ))
        connection.commit()
    finally:
        cursor.close()
        connection.close()
    return {
        'file_path': file_path,
        'url': url,
        'bucket': bucket,
        'provider': provider,
        'file_size': file_size,
        'filename': original_filename
    }

# Initialize cloud storage service
cloud_storage = None
try:
    cloud_storage = GoogleCloudStorageService()
    logger.info("Google Cloud Storage service initialized successfully")
except Exception as e:
    logger.warning(f"Failed to initialize Google Cloud Storage: {e}")
    logger.info("Will fall back to local storage for file uploads")
    cloud_storage = None
