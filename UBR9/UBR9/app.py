from flask import Flask, request, jsonify, render_template, session, redirect, url_for, send_from_directory, send_file
from flask_cors import CORS
import bcrypt
from datetime import datetime, timedelta
import os
from werkzeug.utils import secure_filename
import json
import random
import warnings
warnings.filterwarnings("ignore", category=UserWarning, module='razorpay')
import razorpay
import logging  # Added for logger
from dotenv import load_dotenv
import time
import re
import traceback

# Load environment variables from .env file
load_dotenv()

from pathlib import Path
from dotenv import load_dotenv
import os
load_dotenv(Path(__file__).with_name(".env"))

USE_GCS = (os.getenv("CLOUD_STORAGE_PROVIDER","").lower() == "gcp")
BUCKET  = os.getenv("GCS_BUCKET_NAME") or os.getenv("GCS_BUCKET")

# Initialize GCS client with proper error handling
gcs_client = None
gcs_bucket = None

if USE_GCS:
    try:
        from google.cloud import storage
        gcs_client = storage.Client()
        if BUCKET:
            gcs_bucket = gcs_client.bucket(BUCKET)
            print(f"GCS initialized successfully with bucket: {BUCKET}")
        else:
            print("Warning: GCS bucket name not specified")
    except Exception as e:
        print(f"Warning: Failed to initialize GCS client: {e}")
        print("Falling back to local storage")
        USE_GCS = False

def save_file(file_bytes, filename, mime="application/octet-stream"):
    name = secure_filename(filename)
    if gcs_bucket:
        gcs_key = f"{time.strftime('%Y/%m/%d')}/{int(time.time())}_{name}"
        gcs_bucket.blob(gcs_key).upload_from_string(file_bytes, content_type=mime)
        return {"storage":"gcs", "gcs_key": gcs_key, "file_path": f"gs://{BUCKET}/{gcs_key}"}
    else:
        # local fallback
        import pathlib
        up = pathlib.Path("uploads"); up.mkdir(exist_ok=True)
        p = up / name
        p.write_bytes(file_bytes)
        return {"storage":"local", "file_path": str(p)}

from database import (
    get_db_connection, generate_custom_id, create_tables,
    allowed_file, get_file_dimensions, send_otp_email, send_quote_email, DB_CONFIG, RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET,
    insert_contact_message, get_user_profile, update_user_profile, update_users_table_for_profile, verify_client_exists
)
import re
import traceback

# Import cloud storage service
try:
    from cloud_storage import cloud_storage
    CLOUD_STORAGE_ENABLED = cloud_storage is not None
    if CLOUD_STORAGE_ENABLED:
        logging.info("Cloud storage service is available")
    else:
        logging.warning("Cloud storage service is not available - falling back to local storage")
except ImportError as e:
    logging.error(f"Failed to import cloud storage: {e}")
    CLOUD_STORAGE_ENABLED = False
    cloud_storage = None

def safe_json_loads(s):
    try:
        return json.loads(s)
    except Exception:
        return {}

def generate_payment_message(amount):
    ub_coins = int(amount // 100)
    return (
        f"🎉 Thank you for your payment of ₹{amount:,.2f}!\n"
        f"You've earned 🪙 {ub_coins} UB Coins 🎁 which can be used for future discounts or rewards."
    )

# Initialize Flask app
app = Flask(__name__)
app.config['SECRET_KEY'] = 'your-secret-key-here-change-in-production'
app.config['UPLOAD_FOLDER'] = os.path.join(os.getcwd(), 'uploads')
app.config['MAX_CONTENT_LENGTH'] = 100 * 1024 * 1024  # 100MB max file size
app.config['TEMPLATES_AUTO_RELOAD'] = True

# Session configuration for remember me functionality
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=30)  # 30 days for remember me

# Add context processor to make client dashboard URL available in all templates
@app.context_processor
def inject_client_dashboard_url():
    def get_client_dashboard_url():
        if 'user_id' in session:
            return f"/client/{session['user_id']}"
        return "/UB3DClient2025"  # Fallback
    return dict(client_dashboard_url=get_client_dashboard_url)



def generate_custom_id(counter_type, year, user_id=None):
    """Generate custom ID using id_counters table."""
    connection = get_db_connection()
    if not connection:
        logger.error("Database connection failed")
        raise Exception("Database connection failed")
    cursor = connection.cursor()
    try:
        effective_user_id = 'GLOBAL' if counter_type == 'client' else user_id
        if counter_type != 'client':
            cursor.execute('SELECT user_id FROM users WHERE user_id = %s', (user_id,))
            if not cursor.fetchone():
                logger.error(f"User ID {user_id} does not exist")
                raise ValueError(f"User ID {user_id} does not exist")
        cursor.execute('''
            SELECT counter FROM id_counters 
            WHERE counter_type = %s AND year = %s AND user_id = %s
            FOR UPDATE
        ''', (counter_type, year, effective_user_id))
        result = cursor.fetchone()
        if result:
            counter = result[0] + 1
            cursor.execute('''
                UPDATE id_counters 
                SET counter = %s 
                WHERE counter_type = %s AND year = %s AND user_id = %s
            ''', (counter, counter_type, year, effective_user_id))
        else:
            counter = 1
            cursor.execute('''
                INSERT INTO id_counters (counter_type, year, user_id, counter)
                VALUES (%s, %s, %s, %s)
            ''', (counter_type, year, effective_user_id, counter))
        connection.commit()
        if counter_type == 'client':
            generated_id = f"UB{year}C{counter}"
        elif counter_type == 'project':
            generated_id = f"{user_id}P{counter}"
        elif counter_type == 'quote':
            generated_id = f"{user_id}Q{counter}"
        elif counter_type == 'order':
            generated_id = f"{user_id}OR{counter}"
        elif counter_type == 'file':
            generated_id = f"{user_id}F{counter}"
        else:
            raise ValueError("Invalid counter type")
        logger.info(f"Generated ID: {generated_id}")
        return generated_id
    except Exception as e:
        connection.rollback()
        logger.error(f"Error in generate_custom_id: {e}")
        raise
    finally:
        cursor.close()
        connection.close()


def add_project_history(project_id, user_id, action, old_status=None, new_status=None, description=None, metadata=None, performed_by=None):
    """Add an entry to project history."""
    try:
        connection = get_db_connection()
        if not connection:
            logger.error("Database connection failed for project history")
            return False
        
        cursor = connection.cursor()
        
        # Use current user as performed_by if not specified
        if performed_by is None:
            performed_by = user_id
        
        # Check if project_history table exists and what columns it has
        cursor.execute("SHOW TABLES LIKE 'project_history'")
        table_exists = cursor.fetchone()
        
        if not table_exists:
            logger.warning("project_history table does not exist, skipping history entry")
            cursor.close()
            connection.close()
            return True
        
        # Get table columns to check what exists
        cursor.execute("DESCRIBE project_history")
        columns = [row[0] for row in cursor.fetchall()]
        
        # Build query based on available columns
        if 'old_status' in columns and 'new_status' in columns:
            cursor.execute('''
                INSERT INTO project_history (project_id, user_id, action, old_status, new_status, description, metadata, performed_by)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ''', (project_id, user_id, action, old_status, new_status, description, metadata, performed_by))
        else:
            # Fallback: insert only basic columns that likely exist
            cursor.execute('''
                INSERT INTO project_history (project_id, user_id, action, description, performed_by)
                VALUES (%s, %s, %s, %s, %s)
            ''', (project_id, user_id, action, description, performed_by))
        
        connection.commit()
        cursor.close()
        connection.close()
        
        logger.info(f"Added project history: {action} for project {project_id}")
        return True
        
    except Exception as e:
        logger.error(f"Error adding project history: {str(e)}")
        return False


# Initialize logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Initialize Razorpay client
# Get Razorpay keys from database.py
razorpay_client = razorpay.Client(auth=(RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET))

CORS(app, resources={r"/*": {"origins": "*"}})  # Allow all origins for testing

# Routes
@app.route('/')
def index():
    try:
        return render_template('index.html')
    except Exception as e:
        logger.error(f"Error rendering index.html: {str(e)}")
        return jsonify({'error': 'Template not found'}), 500

@app.route('/signup')
def signup():
    return render_template('signup.html')

@app.route('/signin')
def signin():
    return render_template('signin.html')

@app.route('/forgot-password')
def forgot_password():
    return render_template('forgot-password.html')

@app.route('/otp-verification')
def otp_verification():
    email = request.args.get('email')
    if not email:
        return redirect(url_for('signup'))
    session['email'] = email
    return render_template('otp-verification.html', email=email)

@app.route('/UB3DClient2025')
def ub3d_client_2025():
    if 'user_id' not in session:
        return redirect(url_for('signin'))
    # Redirect to client-specific dashboard
    return redirect(url_for('client_dashboard', client_id=session['user_id']))

@app.route('/client/<client_id>')
def client_dashboard(client_id):
    """Client-specific dashboard route"""
    if 'user_id' not in session:
        logger.info(f"Unauthorized access attempt to client dashboard: {client_id}")
        return redirect(url_for('signin'))
    
    # Verify that the requested client_id exists and is valid
    if not verify_client_exists(client_id):
        logger.warning(f"Access attempt to non-existent client dashboard: {client_id}")
        return redirect(url_for('client_dashboard', client_id=session['user_id']))
    
    # Verify that the logged-in user matches the requested client_id
    if session['user_id'] != client_id:
        logger.info(f"User {session['user_id']} redirected from {client_id} to their own dashboard")
        # Redirect to correct client dashboard for the logged-in user
        return redirect(url_for('client_dashboard', client_id=session['user_id']))
    
    logger.info(f"Client {client_id} accessed their dashboard successfully")
    return render_template('UB3DClient2025.html', 
                         user_name=session.get('name', 'User'),
                         client_id=client_id)

@app.route('/upload')
def upload_page():
    if 'user_id' not in session:
        return redirect(url_for('signin'))
    return render_template('upload.html', user_name=session.get('name', 'User'))

@app.route('/uploads/<filename>')
def uploaded_file(filename):
    return send_from_directory(app.config['UPLOAD_FOLDER'], filename)

@app.route('/uploads/clients/<filename>')
def uploaded_client_file(filename):
    clients_dir = os.path.join(app.config['UPLOAD_FOLDER'], 'clients')
    return send_from_directory(clients_dir, filename)

# Cloud storage download routes
@app.route('/api/download-file/<file_id>')
def download_file(file_id):
    """Generate download URL for cloud-stored file"""
    try:
        if 'user_id' not in session:
            return jsonify({'error': 'Authentication required'}), 401

        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = connection.cursor()
        
        # Verify user owns this file and get file info
        cursor.execute('''
            SELECT pf.cloud_file_path, pf.filename, pf.is_cloud_stored, pf.file_path
            FROM project_files pf
            JOIN projects p ON pf.project_id = p.project_id
            WHERE pf.file_id = %s AND p.user_id = %s
        ''', (file_id, session['user_id']))
        
        result = cursor.fetchone()
        cursor.close()
        connection.close()
        
        if not result:
            return jsonify({'error': 'File not found'}), 404
        
        cloud_file_path, filename, is_cloud_stored, local_file_path = result
        
        if is_cloud_stored and CLOUD_STORAGE_ENABLED and cloud_storage:
            # Generate cloud download URL
            download_url = cloud_storage.generate_download_url(cloud_file_path, expiration=300)  # 5 minutes
            
            if not download_url:
                return jsonify({'error': 'Failed to generate download URL'}), 500
            
            return jsonify({
                'download_url': download_url,
                'filename': filename,
                'expires_in': 300,
                'storage_type': 'cloud'
            }), 200
        
        elif local_file_path and os.path.exists(local_file_path):
            # For local files, return the direct URL
            return jsonify({
                'download_url': url_for('uploaded_file', filename=filename, _external=True),
                'filename': filename,
                'expires_in': None,
                'storage_type': 'local'
            }), 200
        
        else:
            return jsonify({'error': 'File not accessible'}), 404
        
    except Exception as e:
        logger.error(f"Error generating download URL for file {file_id}: {e}")
        return jsonify({'error': 'Failed to generate download URL'}), 500

@app.route('/api/file-preview/<file_id>')
def get_file_preview(file_id):
    """Get file preview/metadata without downloading"""
    try:
        if 'user_id' not in session:
            return jsonify({'error': 'Authentication required'}), 401

        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = connection.cursor()
        
        cursor.execute('''
            SELECT pf.filename, pf.file_size, pf.file_type, pf.dimensions, pf.volume, 
                   pf.created_at, pf.is_cloud_stored, pf.cloud_metadata
            FROM project_files pf
            JOIN projects p ON pf.project_id = p.project_id
            WHERE pf.file_id = %s AND p.user_id = %s
        ''', (file_id, session['user_id']))
        
        result = cursor.fetchone()
        cursor.close()
        connection.close()
        
        if not result:
            return jsonify({'error': 'File not found'}), 404
        
        cloud_metadata = {}
        try:
            if result[7]:  # cloud_metadata
                cloud_metadata = json.loads(result[7])
        except:
            pass
        
        return jsonify({
            'filename': result[0],
            'file_size': result[1],
            'file_type': result[2],
            'dimensions': json.loads(result[3]) if result[3] else {},
            'volume': result[4],
            'upload_date': result[5].isoformat() if result[5] else None,
            'is_cloud_stored': result[6],
            'cloud_metadata': cloud_metadata
        }), 200
        
    except Exception as e:
        logger.error(f"Error getting file preview for {file_id}: {e}")
        return jsonify({'error': 'Failed to get file preview'}), 500

@app.route('/projects')
def projects():
    if 'user_id' not in session:
        return redirect(url_for('signin'))
    return render_template('projects.html', user_name=session.get('name', 'User'))

@app.route('/projects/<project_id>/<path:filename>')
def serve_project_file(project_id, filename):
    """Serve project files from cloud storage or local storage"""
    if 'user_id' not in session:
        return jsonify({'error': 'Authentication required'}), 401
    
    try:
        user_id = session['user_id']
        logger.info(f"DEBUG: Attempting to serve file {filename} from project {project_id} for user {user_id}")
        
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = connection.cursor()
        
        # Find the file in the database
        cursor.execute('''
            SELECT pf.file_path, pf.cloud_file_path, pf.gcs_key, pf.is_cloud_stored, pf.filename
            FROM project_files pf
            JOIN projects p ON pf.project_id = p.project_id
            WHERE p.project_id = %s AND p.user_id = %s AND pf.filename LIKE %s
            ORDER BY pf.id DESC
            LIMIT 1
        ''', (project_id, user_id, f'%{filename.split("/")[-1]}%'))
        
        result = cursor.fetchone()
        logger.info(f"DEBUG: Database query result: {result}")
        
        cursor.close()
        connection.close()
        
        if not result:
            logger.error(f"File not found in database: {filename} in project {project_id} for user {user_id}")
            # Try direct cloud storage access as fallback
            if CLOUD_STORAGE_ENABLED and cloud_storage:
                cloud_file_path = f"projects/{project_id}/{filename}"
                logger.info(f"Attempting direct cloud storage access: {cloud_file_path}")
                
                # Try generating signed URL first
                download_url = cloud_storage.generate_download_url(cloud_file_path, expiration=300)
                
                if download_url:
                    logger.info(f"Generated direct cloud download URL successfully")
                    return redirect(download_url)
                else:
                    # If signed URL fails, use direct public URL
                    direct_url = f"https://storage.cloud.google.com/{cloud_storage.bucket_name}/{cloud_file_path}"
                    logger.info(f"Using direct public GCS URL: {direct_url}")
                    return redirect(direct_url)
            
            return "File not found", 404
        
        file_path, cloud_file_path, gcs_key, is_cloud_stored, original_filename = result
        logger.info(f"DEBUG: File details - path: {file_path}, cloud_file_path: {cloud_file_path}, gcs_key: {gcs_key}, is_cloud_stored: {is_cloud_stored}")
        
        if is_cloud_stored and CLOUD_STORAGE_ENABLED and cloud_storage:
            # Use cloud_file_path as the primary cloud path, fallback to gcs_key
            cloud_file_path_to_use = cloud_file_path or gcs_key or file_path
            logger.info(f"DEBUG: Generating download URL for cloud file: {cloud_file_path_to_use}")
            download_url = cloud_storage.generate_download_url(cloud_file_path_to_use, expiration=300)
            
            if download_url:
                logger.info(f"DEBUG: Generated download URL successfully, redirecting...")
                return redirect(download_url)
            else:
                logger.error(f"Failed to generate download URL for cloud file: {cloud_file_path_to_use}")
                # Fallback to direct public URL
                direct_url = f"https://storage.cloud.google.com/{cloud_storage.bucket_name}/{cloud_file_path_to_use}"
                logger.info(f"Using direct public GCS URL fallback: {direct_url}")
                return redirect(direct_url)
        else:
            # Serve local file
            if os.path.exists(file_path):
                return send_file(file_path, as_attachment=True, download_name=original_filename)
            else:
                logger.error(f"Local file not found: {file_path}")
                return "File not found", 404
                
    except Exception as e:
        logger.error(f"Error serving project file {filename} from project {project_id}: {e}")
        return "Internal server error", 500

@app.route('/coming-soon')
def coming_soon():
    return render_template('coming-soon.html')

@app.route('/debug/cloud-files')
def debug_cloud_files():
    """Debug route to check all cloud-stored files"""
    try:
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = connection.cursor(dictionary=True)
        
        # Get all cloud-stored files
        cursor.execute('''
            SELECT pf.file_id, pf.project_id, pf.filename, pf.file_path, 
                   pf.cloud_file_path, pf.gcs_key, pf.is_cloud_stored, 
                   pf.created_at, p.user_id
            FROM project_files pf
            JOIN projects p ON pf.project_id = p.project_id
            WHERE pf.is_cloud_stored = TRUE
            ORDER BY pf.created_at DESC
            LIMIT 10
        ''')
        
        files = cursor.fetchall()
        
        cursor.close()
        connection.close()
        
        return jsonify({
            'cloud_files': files,
            'total_files': len(files),
            'gcs_enabled': CLOUD_STORAGE_ENABLED,
            'bucket': cloud_storage.bucket_name if cloud_storage else 'Not available'
        })
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/debug/project-files/<project_id>')
def debug_project_files(project_id):
    """Debug route to inspect project files in database"""
    if 'user_id' not in session:
        return jsonify({'error': 'Authentication required'}), 401
    
    try:
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = connection.cursor(dictionary=True)
        
        # Get all files for this project
        cursor.execute('''
            SELECT pf.id, pf.filename, pf.file_path, pf.cloud_file_path, pf.gcs_key, pf.is_cloud_stored, 
                   pf.created_at, p.user_id, p.status
            FROM project_files pf
            JOIN projects p ON pf.project_id = p.project_id
            WHERE p.project_id = %s
            ORDER BY pf.created_at DESC
        ''', (project_id,))
        
        files = cursor.fetchall()
        
        cursor.close()
        connection.close()
        
        return jsonify({
            'project_id': project_id,
            'files': files,
            'total_files': len(files)
        })
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/test-debug')
def test_debug():
    """Debug route to test authentication and orders"""
    is_authenticated = 'user_id' in session
    user_info = {}
    if is_authenticated:
        user_info = {
            'user_id': session.get('user_id'),
            'name': session.get('name'),
            'email': session.get('email')
        }
    
    return f"""
    <html>
    <head><title>Debug Info</title></head>
    <body>
        <h1>Debug Information</h1>
        <p><strong>Authenticated:</strong> {is_authenticated}</p>
        <p><strong>User Info:</strong> {user_info}</p>
        <p><a href="/signin">Sign In</a> | <a href="/orders">Orders Page</a></p>
        <script>
            console.log('Debug page loaded');
            console.log('Session authenticated:', {is_authenticated});
            console.log('User info:', {user_info});
        </script>
    </body>
    </html>
    """

@app.route('/admin-dashboard')
def admin_dashboard():
    if 'user_id' not in session:
        return redirect(url_for('signin'))

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)

    # Dashboard Stats
    cursor.execute("SELECT COUNT(*) AS pending_quotes FROM projects WHERE status='uploaded'")
    pending_quotes = cursor.fetchone()['pending_quotes']

    cursor.execute("SELECT COUNT(*) AS active_orders FROM projects WHERE status IN ('approved', 'printing')")
    active_orders = cursor.fetchone()['active_orders']

    cursor.execute("SELECT COUNT(*) AS total_users FROM users")
    total_users = cursor.fetchone()['total_users']

    cursor.execute("SELECT IFNULL(SUM(amount),0) AS monthly_revenue FROM projects WHERE status='paid' AND MONTH(updated_at) = MONTH(CURRENT_DATE()) AND YEAR(updated_at) = YEAR(CURRENT_DATE())")
    monthly_revenue = cursor.fetchone()['monthly_revenue']

    stats = {
        'pending_quotes': pending_quotes,
        'active_orders': active_orders,
        'total_users': total_users,
        'monthly_revenue': monthly_revenue
    }

    # Recent Quotes (last 5 needing quote)
    cursor.execute("""
        SELECT p.project_id, p.project_name, u.name AS client_name, p.created_at AS submitted_at, p.status,
            (SELECT COUNT(*) FROM project_files pf WHERE pf.project_id = p.project_id) AS file_count
        FROM projects p
        JOIN users u ON p.user_id = u.user_id
        WHERE p.status = 'uploaded'
        ORDER BY p.created_at DESC
        LIMIT 5
    """)
    recent_quotes = cursor.fetchall()

    # Quote Management Table (all needing quote)
    cursor.execute("""
        SELECT p.project_id, p.project_name, u.name AS client_name, p.created_at AS submitted_at, p.status,
            (SELECT COUNT(*) FROM project_files pf WHERE pf.project_id = p.project_id) AS file_count
        FROM projects p
        JOIN users u ON p.user_id = u.user_id
        WHERE p.status = 'uploaded'
        ORDER BY p.created_at DESC
    """)
    quotes = cursor.fetchall()

    # Orders Management Table (active orders)
    cursor.execute("""
        SELECT o.order_id, o.project_id, u.name AS client_name, o.order_status AS status, o.created_at, o.updated_at,
            IFNULL(f.farm_name, 'N/A') AS print_farm,
            IFNULL(o.order_status, 'pending') AS status,
            IFNULL(o.progress, 0) AS progress
        FROM orders o
        JOIN users u ON o.user_id = u.user_id
        LEFT JOIN farm_operators f ON o.assigned_farm_id = f.user_id
        WHERE o.order_status IN ('approved', 'printing')
        ORDER BY o.updated_at DESC
    """)
    orders = cursor.fetchall()
    # Add dummy remaining_time for now
    for order in orders:
        order['remaining_time'] = 'N/A'

    # User Management Section
    cursor.execute("SELECT COUNT(*) AS total_users FROM users")
    total_users = cursor.fetchone()['total_users']
    cursor.execute("SELECT COUNT(*) AS active_clients FROM users WHERE purpose='personal' AND is_verified=1")
    active_clients = cursor.fetchone()['active_clients']
    cursor.execute("SELECT COUNT(*) AS print_farms FROM users WHERE purpose='industry'")
    print_farms = cursor.fetchone()['print_farms']
    cursor.execute("SELECT COUNT(*) AS new_users_this_month FROM users WHERE MONTH(created_at) = MONTH(CURRENT_DATE()) AND YEAR(created_at) = YEAR(CURRENT_DATE())")
    new_users_this_month = cursor.fetchone()['new_users_this_month']
    user_stats = {
        'total_users': total_users,
        'active_clients': active_clients,
        'active_clients_percentage': round((active_clients/total_users)*100, 1) if total_users else 0,
        'print_farms': print_farms,
        'print_farms_percentage': round((print_farms/total_users)*100, 1) if total_users else 0,
        'new_users_this_month': new_users_this_month
    }
    cursor.execute("""
        SELECT name, email, purpose AS type, created_at AS joined_at, IF(is_verified, 'Active', 'Inactive') AS status, user_id AS id
        FROM users
        ORDER BY created_at DESC
        LIMIT 10
    """)
    recent_users = cursor.fetchall()

    # Analytics Section
    cursor.execute("SELECT IFNULL(SUM(amount),0) AS revenue_this_month FROM projects WHERE status='paid' AND MONTH(updated_at) = MONTH(CURRENT_DATE()) AND YEAR(updated_at) = YEAR(CURRENT_DATE())")
    revenue_this_month = cursor.fetchone()['revenue_this_month']
    cursor.execute("SELECT IFNULL(SUM(amount),0) AS revenue_last_month FROM projects WHERE status='paid' AND MONTH(updated_at) = MONTH(DATE_SUB(CURRENT_DATE(), INTERVAL 1 MONTH)) AND YEAR(updated_at) = YEAR(DATE_SUB(CURRENT_DATE(), INTERVAL 1 MONTH))")
    revenue_last_month = cursor.fetchone()['revenue_last_month']
    cursor.execute("SELECT COUNT(*) AS total_orders FROM orders")
    total_orders = cursor.fetchone()['total_orders']
    cursor.execute("SELECT COUNT(*) AS completed_orders FROM orders WHERE order_status='completed'")
    completed_orders = cursor.fetchone()['completed_orders']
    success_rate = round((completed_orders/total_orders)*100, 1) if total_orders else 0
    revenue_growth = round(((revenue_this_month - revenue_last_month)/revenue_last_month)*100, 1) if revenue_last_month else 100
    analytics = {
        'revenue_this_month': revenue_this_month,
        'revenue_last_month': revenue_last_month,
        'revenue_growth': revenue_growth,
        'total_orders': total_orders,
        'completed_orders': completed_orders,
        'success_rate': success_rate
    }

    cursor.close()
    connection.close()

    return render_template(
        'admin-dashboard.html',
        stats=stats,
        recent_quotes=recent_quotes,
        quotes=quotes,
        orders=orders,
        user_stats=user_stats,
        recent_users=recent_users,
        analytics=analytics,
        active_section='dashboard',
        current_user={'name': session.get('name', 'Admin'), 'role': 'Administrator'}
    )

@app.route('/terms-and-conditions')
def terms_and_conditions():
    return render_template('terms-and-conditions.html')

@app.route('/privacy-policy')
def privacy_policy():
    return render_template('privacy-policy.html')

@app.route('/profile')
def profile():
    if 'user_id' not in session:
        return redirect(url_for('signin'))
    
    # Fetch user data from database
    connection = get_db_connection()
    user_data = {}
    
    if connection:
        try:
            cursor = connection.cursor(dictionary=True)
            cursor.execute("SELECT * FROM users WHERE user_id = %s", (session['user_id'],))
            user_row = cursor.fetchone()
            
            if user_row:
                user_data = {
                    'first_name': user_row.get('first_name', ''),
                    'last_name': user_row.get('last_name', ''),
                    'email': user_row.get('email', ''),
                    'phone': user_row.get('phone', ''),
                    'address': user_row.get('address', ''),
                    'city': user_row.get('city', ''),
                    'state': user_row.get('state', ''),
                    'zip_code': user_row.get('zip_code', ''),
                    'country': user_row.get('country', ''),
                    'company': user_row.get('company', ''),
                    'job_title': user_row.get('job_title', '')
                }
        except Exception as e:
            logger.error(f"Error fetching user data: {e}")
        finally:
            cursor.close()
            connection.close()
    
    return render_template('profile.html', 
                         user_name=session.get('name', 'User'), 
                         user_data=user_data)

@app.route('/community')
def community():
    if 'user_id' not in session:
        return redirect(url_for('signin'))
    user_name = session.get('name', 'User')
    return render_template('community.html', user_name=user_name)

@app.route('/products')
def products():
    return render_template('products.html')

@app.route('/shop')
def shop():
    return render_template('shop.html')

@app.route('/cart')
def cart():
    if 'user_id' not in session:
        return redirect(url_for('signin'))
    return render_template('cart.html')

@app.route('/checkout')
def checkout():
    if 'user_id' not in session:
        return redirect(url_for('signin'))
    return render_template('checkout.html')

@app.route('/order')
def order():
    if 'user_id' not in session:
        return redirect(url_for('signin'))
    return render_template('order.html')

@app.route('/order-success')
def order_success():
    return render_template('order-success.html')

@app.route('/orders')
def orders():
    if 'user_id' not in session:
        return redirect(url_for('signin'))
    user_name = session.get('name', 'User')
    return render_template('orders.html', user_name=user_name)

@app.route('/order-success.html')
def order_success_html():
    return render_template('order-success.html')

@app.route('/payment', methods=['GET', 'POST'])
def payment():
    if 'user_id' not in session:
        return redirect(url_for('signin'))

    if request.method == 'POST':
        try:
            data = request.get_json()
            amount = data.get('amount')  # Amount in paisa (e.g., 50000 for ₹500)
            if not amount:
                return jsonify({'error': 'Amount is required'}), 400

            order_data = {
                'amount': amount,
                'currency': 'INR',
                'receipt': f"order_{session['user_id']}_{datetime.now().timestamp()}",
                'payment_capture': 1
            }
            order = razorpay_client.order.create(data=order_data)
            return jsonify({
                'order_id': order['id'],
                'amount': order['amount'],
                'currency': order['currency'],
                'key_id': RAZORPAY_KEY_ID
            }), 200
        except Exception as e:
            logger.error(f"Error creating Razorpay order: {str(e)}")
            return jsonify({'error': 'Failed to create payment order'}), 500

    return render_template('payment.html')

@app.route('/api/check-session', methods=['GET'])
def check_session():
    if 'user_id' in session:
        return jsonify({
            'user_id': session['user_id'],
            'user_name': session.get('name', 'User'),
            'email': session.get('email', '')
        }), 200
    return jsonify({'error': 'Not authenticated'}), 401

@app.route('/api/register', methods=['POST'])
def register():
    try:
        data = request.get_json()
        
        # Log the incoming data for debugging
        logger.info(f"Registration attempt with data: {data}")
        
        required_fields = ['name', 'location', 'purpose', 'mobile', 'email', 'password']
        for field in required_fields:
            if field not in data or not data[field]:
                logger.error(f"Missing or empty required field: {field}")
                return jsonify({'error': f'{field} is required'}), 400
        
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = connection.cursor()
        cursor.execute("SELECT user_id FROM users WHERE email = %s", (data['email'],))
        if cursor.fetchone():
            cursor.close()
            connection.close()
            logger.error(f"User already exists with email: {data['email']}")
            return jsonify({'error': 'User already exists with this email'}), 400
        
        # Validate mobile number: must start with country code (e.g., +91) and followed by exactly 10 digits
        if not re.match(r"^\+\d{1,4}\d{10}$", data['mobile']):
            logger.error(f"Invalid mobile number format: {data['mobile']}")
            return jsonify({'error': 'Mobile number must include country code and exactly 10 digits (e.g., +911234567890)'}), 400

        # Validate full name: only alphabets and spaces allowed
        if not re.match(r'^[A-Za-z ]+$', data['name']):
            logger.error(f"Invalid name format: {data['name']}")
            return jsonify({'error': 'Full Name should only contain alphabets and spaces.'}), 400

        hashed_password = bcrypt.hashpw(data['password'].encode('utf-8'), bcrypt.gensalt())
        year = datetime.now().strftime('%Y')
        user_id = generate_custom_id('client', year)
        
        if not user_id:
            cursor.close()
            connection.close()
            return jsonify({'error': 'Failed to generate user ID'}), 500
        
        user_data = (
            user_id,
            data['name'],
            data['location'],
            data['purpose'],
            data['mobile'],
            data['email'],
            hashed_password.decode('utf-8'),
            5  # Set ub_coins to 5 by default
        )
        cursor.execute('''
            INSERT INTO users (user_id, name, location, purpose, mobile, email, password, ub_coins)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        ''', user_data)
        
        otp = random.randint(100000, 999999)
        expires_at = datetime.now() + timedelta(minutes=10)
        
        cursor.execute('''
            INSERT INTO otp_codes (email, otp_code, expires_at)
            VALUES (%s, %s, %s)
        ''', (data['email'], otp, expires_at))
        
        connection.commit()
        cursor.close()
        connection.close()
        
        if send_otp_email(data['email'], otp):
            return jsonify({
                'message': 'Registration successful! Please check your email for OTP verification.',
                'user_id': user_id,
                'email': data['email']
            }), 201
        else:
            return jsonify({'error': 'Registration successful but failed to send OTP email'}), 201
            
    except Exception as e:
        logger.error(f"Error in register: {str(e)}")
        return jsonify({'error': 'Registration failed'}), 500

@app.route('/api/verify-otp', methods=['POST'])
def verify_otp():
    try:
        data = request.get_json()
        email = data.get('email')
        otp = data.get('otp')
        
        if not email or not otp:
            return jsonify({'error': 'Email and OTP are required'}), 400
        
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = connection.cursor()
        
        cursor.execute('''
            SELECT otp_id FROM otp_codes 
            WHERE email = %s AND otp_code = %s AND expires_at > NOW() AND is_used = FALSE
        ''', (email, otp))
        
        otp_record = cursor.fetchone()
        if not otp_record:
            cursor.close()
            connection.close()
            return jsonify({'error': 'Invalid or expired OTP'}), 400
        
        cursor.execute('UPDATE otp_codes SET is_used = TRUE WHERE otp_id = %s', (otp_record[0],))
        cursor.execute('UPDATE users SET is_verified = TRUE WHERE email = %s', (email,))
        
        cursor.execute('SELECT user_id, name FROM users WHERE email = %s', (email,))
        user = cursor.fetchone()
        if user:
            session['user_id'] = user[0]
            session['name'] = user[1]
            session['email'] = email
        
        connection.commit()
        cursor.close()
        connection.close()
        
        return jsonify({
            'message': 'Email verified successfully!',
            'client_id': user[0] if user else None
        }), 200
        
    except Exception as e:
        logger.error(f"Error in verify_otp: {str(e)}")
        return jsonify({'error': 'OTP verification failed'}), 500

@app.route('/api/resend-otp', methods=['POST'])
def resend_otp():
    try:
        data = request.get_json()
        email = data.get('email')
        
        if not email:
            return jsonify({'error': 'Email is required'}), 400
        
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = connection.cursor()
        
        otp = random.randint(100000, 999999)
        expires_at = datetime.now() + datetime.timedelta(minutes=10)
        
        cursor.execute('''
            INSERT INTO otp_codes (email, otp_code, expires_at)
            VALUES (%s, %s, %s)
        ''', (email, otp, expires_at))
        
        connection.commit()
        cursor.close()
        connection.close()
        
        send_otp_email(email, otp)
        
        return jsonify({'message': 'OTP resent successfully'}), 200
        
    except Exception as e:
        logger.error(f"Error in resend_otp: {str(e)}")
        return jsonify({'error': 'Failed to resend OTP'}), 500

@app.route('/api/login', methods=['POST'])
def login():
    try:
        data = request.get_json()
        email = data.get('email')
        password = data.get('password')
        remember_me = data.get('remember_me', False)  # Get remember me option
        
        logging.info(f"Login attempt for email: {email}, remember_me: {remember_me}")
        
        if not email or not password:
            logging.warning(f"Missing email or password in login attempt")
            return jsonify({'error': 'Email and password are required'}), 400
        
        connection = get_db_connection()
        if not connection:
            logging.error("Database connection failed during login")
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = connection.cursor()
        cursor.execute('''
            SELECT user_id, name, email, password, is_verified 
            FROM users WHERE email = %s
        ''', (email,))
        
        user = cursor.fetchone()
        if not user:
            logging.warning(f"User not found for email: {email}")
            cursor.close()
            connection.close()
            return jsonify({'error': 'Invalid credentials'}), 401
        
        if not bcrypt.checkpw(password.encode('utf-8'), user[3].encode('utf-8')):
            logging.warning(f"Invalid password for email: {email}")
            cursor.close()
            connection.close()
            return jsonify({'error': 'Invalid credentials'}), 401
        
        if not user[4]:
            logging.warning(f"Unverified user attempted login: {email}")
            cursor.close()
            connection.close()
            return jsonify({'error': 'Please verify your email first'}), 401
        
        logging.info(f"Successful login for user: {email}")
        
        # Set session data
        session['user_id'] = user[0]
        session['email'] = user[2]
        session['name'] = user[1]
        
        # If remember me is checked, make the session permanent
        if remember_me:
            session.permanent = True
            logging.info(f"Session set to permanent for user: {email}")
        else:
            session.permanent = False
        
        cursor.close()
        connection.close()
        
        return jsonify({
            'message': 'Login successful',
            'user': {
                'id': user[0],
                'name': user[1],
                'email': user[2]
            },
            'client_id': user[0]  # Add client_id for redirection
        }), 200
        
    except Exception as e:
        logger.error(f"Error in login: {str(e)}")
        return jsonify({'error': 'Login failed'}), 500

@app.route('/api/logout', methods=['POST'])
def logout():
    try:
        # Clear the session
        session.clear()
        
        return jsonify({
            'message': 'Logged out successfully',
            'clear_remember': True  # Signal frontend to clear localStorage
        }), 200
    except Exception as e:
        logger.error(f"Error in logout: {str(e)}")
        return jsonify({'error': 'Logout failed'}), 500

@app.route('/update-profile', methods=['POST'])
def update_profile():
    if 'user_id' not in session:
        return jsonify({'error': 'Authentication required'}), 401
    
    try:
        data = request.get_json()
        
        # Validate required fields
        if not data:
            return jsonify({'error': 'No data provided'}), 400
        
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = connection.cursor()
        
        # Update user profile
        update_query = """
            UPDATE users SET 
                first_name = %s, last_name = %s, phone = %s, 
                address = %s, city = %s, state = %s, zip_code = %s, 
                country = %s, company = %s, job_title = %s
            WHERE user_id = %s
        """
        
        cursor.execute(update_query, (
            data.get('firstName', ''),
            data.get('lastName', ''),
            data.get('phone', ''),
            data.get('address', ''),
            data.get('city', ''),
            data.get('state', ''),
            data.get('zipCode', ''),
            data.get('country', ''),
            data.get('company', ''),
            data.get('jobTitle', ''),
            session['user_id']
        ))
        
        connection.commit()
        cursor.close()
        connection.close()
        
        return jsonify({'success': True, 'message': 'Profile updated successfully'}), 200
        
    except Exception as e:
        logger.error(f"Error updating profile: {e}")
        return jsonify({'error': 'Failed to update profile'}), 500

@app.route('/api/upload-project', methods=['POST'])
def upload_project():
    try:
        if 'user_id' not in session:
            return jsonify({'error': 'Authentication required'}), 401

        user_id = session['user_id']
        project_name = request.form.get('project_name')
        purpose = request.form.get('purpose')
        consultation = request.form.get('consultation', 'false').lower() == 'true'
        description = request.form.get('description', '')

        if not all([project_name, purpose]):
            return jsonify({'error': 'Missing required fields: project_name and purpose are required'}), 400

        if purpose not in ['functional', 'ideal']:
            purpose = 'functional' # Ensure purpose is 'functional' if invalid

        if 'files' not in request.files:
            return jsonify({'error': 'No files uploaded'}), 400

        files = request.files.getlist('files')
        if not files or files[0].filename == '':
            return jsonify({'error': 'No files selected'}), 400

        # Ensure upload directory exists (for fallback local storage)
        os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
        if not os.access(app.config['UPLOAD_FOLDER'], os.W_OK):
            return jsonify({'error': 'Upload directory is not writable'}), 500

        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = connection.cursor()

        year = datetime.now().strftime('%Y')
        project_id = generate_custom_id('project', year, user_id)
        file_count = len([f for f in files if allowed_file(f.filename)])

        project_data = (
            project_id, user_id, project_name, purpose, file_count, consultation,
            description, 0.0, 'uploaded', datetime.now()
        )

        cursor.execute('''
            INSERT INTO projects (project_id, user_id, project_name, purpose, file_count, consultation,
                                 description, amount, status, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ''', project_data)

        uploaded_files = []
        
        for file in files:
            logger.debug(f"Files received: {[f.filename for f in files]}")
            logger.debug(f"Uploaded file: {file.filename}, Content-Type: {file.content_type}")
            
            if file and allowed_file(file.filename):
                file_extension = file.filename.rsplit('.', 1)[1].lower()
                original_filename = secure_filename(file.filename)
                file_id = generate_custom_id('file', year, user_id=user_id)
                quality = request.form.get(f'quality_{original_filename}', '0.2mm - 0.4mm Nozzle (Default)')
                file_description = request.form.get(f'file_description_{original_filename}', '')
                
                # Variables to store file info
                file_path = None
                file_size = 0
                cloud_file_path = None
                cloud_url = None
                is_cloud_stored = False
                cloud_metadata = {}
                
                # Always save temporarily to local folder first
                local_path = os.path.join(app.config['UPLOAD_FOLDER'], original_filename)
                file.save(local_path)
                file_size = os.path.getsize(local_path)
                dimensions, volume = get_file_dimensions(local_path, file_extension)
                
                try:
                    # Try to upload to cloud storage
                    if CLOUD_STORAGE_ENABLED and cloud_storage:
                        logger.info(f"Uploading {original_filename} to cloud storage...")
                        
                        # Generate cloud filename with project organization
                        cloud_filename = cloud_storage.generate_project_filename(project_id, original_filename)
                        
                        # Upload to GCS
                        gcs_url = cloud_storage.upload_to_gcs(local_path, cloud_filename)
                        
                        cloud_file_path = cloud_filename
                        cloud_url = gcs_url
                        is_cloud_stored = True
                        cloud_metadata = {
                            'provider': 'gcp',
                            'bucket': cloud_storage.bucket_name,
                            'upload_timestamp': datetime.now().isoformat()
                        }
                        
                        file_path = cloud_file_path  # Store cloud path in file_path field
                        
                        logger.info(f"Successfully uploaded {original_filename} to cloud storage")
                        
                        # Optional: Remove local file after successful cloud upload
                        # Uncomment the lines below if you want to save local storage space
                        # try:
                        #     os.remove(local_path)
                        # except:
                        #     pass
                        
                    else:
                        # Use local storage
                        logger.info(f"Using local storage for {original_filename}")
                        file_path = local_path
                        is_cloud_stored = False
                        
                except Exception as cloud_error:
                    logger.error(f"Cloud upload failed for {original_filename}: {cloud_error}")
                    
                    # Fallback to local storage
                    logger.info(f"Falling back to local storage for {original_filename}")
                    file_path = local_path
                    is_cloud_stored = False

                # Insert file record with cloud storage fields
                cursor.execute('''
                    INSERT INTO project_files (
                        file_id, project_id, filename, file_path, file_size, file_type, is_configured,
                        print_type, material, color, infill_percentage, scale, post_processing, 
                        dimensions, volume, created_at, quality, file_description,
                        cloud_file_path, cloud_provider, cloud_url, is_cloud_stored, cloud_metadata
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ''', (
                    file_id, project_id, original_filename, file_path, file_size, file_extension, False,
                    None, None, None, 20, 1.0, json.dumps({"painting": False, "electroplating": False}),
                    json.dumps(dimensions), volume, datetime.now(), quality, file_description,
                    cloud_file_path, 'gcp', cloud_url, is_cloud_stored, 
                    json.dumps(cloud_metadata) if cloud_metadata else None
                ))
                
                uploaded_files.append({
                    'id': file_id,
                    'original_name': original_filename,
                    'path': f"/uploads/{original_filename}" if not is_cloud_stored else cloud_url,
                    'cloud_path': cloud_file_path,
                    'size': file_size,
                    'dimensions': dimensions,
                    'volume': volume,
                    'is_configured': False,
                    'painting': False,
                    'electroplating': False,
                    'project_id': project_id,
                    'quality': quality,
                    'file_description': file_description,
                    'is_cloud_stored': is_cloud_stored
                })
                
            else:
                connection.rollback()
                cursor.close()
                connection.close()
                return jsonify({'error': f'Invalid file format: {file.filename}'}), 400

        if not uploaded_files:
            connection.rollback()
            cursor.close()
            connection.close()
            return jsonify({'error': 'No valid files uploaded'}), 400

        try:
            valid_files = [f for f in uploaded_files if f['dimensions']['x'] > 0 and f['dimensions']['y'] > 0 and f['dimensions']['z'] > 0]
            if valid_files:
                max_dimensions = {
                    'x': max(f['dimensions']['x'] for f in valid_files),
                    'y': max(f['dimensions']['y'] for f in valid_files),
                    'z': max(f['dimensions']['z'] for f in valid_files)
                }
            else:
                max_dimensions = {'x': 0, 'y': 0, 'z': 0}
            total_volume = sum(f['volume'] for f in uploaded_files if f['volume'] > 0)
            logger.info(f"Project {project_id} dimensions: {max_dimensions}, volume: {total_volume}")
        except Exception as e:
            logger.error(f"Error calculating project dimensions: {str(e)}")
            connection.rollback()
            cursor.close()
            connection.close()
            return jsonify({'error': 'Failed to calculate project dimensions'}), 500

        connection.commit()
        cursor.close()
        connection.close()

        storage_info = "uploaded to cloud storage" if any(f['is_cloud_stored'] for f in uploaded_files) else "uploaded locally"
        
        return jsonify({
            'message': f'Project {storage_info} successfully',
            'project_id': project_id,
            'uploaded_files': uploaded_files,
            'cloud_storage_used': any(f['is_cloud_stored'] for f in uploaded_files)
        }), 201

    except Exception as e:
        logger.error(f"Error in upload_project: {str(e)}")
        traceback.print_exc()  # Print full traceback to terminal
        return jsonify({'error': f'Failed to upload project: {str(e)}', 'traceback': traceback.format_exc()}), 500

        try:
            valid_files = [f for f in uploaded_files if f['dimensions']['x'] > 0 and f['dimensions']['y'] > 0 and f['dimensions']['z'] > 0]
            if valid_files:
                max_dimensions = {
                    'x': max(f['dimensions']['x'] for f in valid_files),
                    'y': max(f['dimensions']['y'] for f in valid_files),
                    'z': max(f['dimensions']['z'] for f in valid_files)
                }
            else:
                max_dimensions = {'x': 0, 'y': 0, 'z': 0}
            total_volume = sum(f['volume'] for f in uploaded_files if f['volume'] > 0)
            logger.info(f"Project {project_id} dimensions: {max_dimensions}, volume: {total_volume}")
        except Exception as e:
            logger.error(f"Error calculating project dimensions: {str(e)}")
            connection.rollback()
            cursor.close()
            connection.close()
            return jsonify({'error': 'Failed to calculate project dimensions'}), 500

        connection.commit()
        cursor.close()
        connection.close()

        return jsonify({
            'message': 'Project uploaded successfully',
            'project_id': project_id,
            'uploaded_files': uploaded_files
        }), 201

    except Exception as e:
        logger.error(f"Error in upload_project: {str(e)}")
        traceback.print_exc()  # Print full traceback to terminal
        return jsonify({'error': f'Failed to upload project: {str(e)}', 'traceback': traceback.format_exc()}), 500

# Material and color config for backend validation and API
MATERIAL_CONFIG = {
    'FDM': {
        'PLA': ['Black', 'White', 'Yellow', 'Red', 'Blue', 'Grey'],
        'ABS': ['Black', 'White', 'Yellow', 'Red', 'Blue', 'Grey'],
        'PETG': ['Black', 'White', 'Yellow', 'Red', 'Blue', 'Grey'],
        'TPU': ['Black', 'White', 'Yellow', 'Red', 'Blue', 'Grey'],
        'ASA': ['Black', 'White', 'Yellow', 'Red', 'Blue', 'Grey'],
        'PA-CF': ['Black'],
        'PETG-CF': ['Black'],
    },
    'SLA': {
        'ABS': ['Grey', 'Transparent'],
        'Nylon': ['Grey', 'Transparent']
    },
    'SLS': {
        'Nylon': ['Grey'],
        'Nylon CF': ['Grey']
    }
}

@app.route('/api/material-options', methods=['GET'])
def get_material_options():
    print_type = request.args.get('print_type')
    if not print_type or print_type not in MATERIAL_CONFIG:
        return jsonify({'error': 'Invalid or missing print_type'}), 400
    return jsonify({'materials': MATERIAL_CONFIG[print_type]}), 200

@app.route('/api/configure-file', methods=['POST'])
def configure_file():
    try:
        if 'user_id' not in session:
            return jsonify({'error': 'Authentication required'}), 401
        data = request.get_json()
        file_id = data.get('file_id')
        print_type = data.get('print_type')
        material = data.get('material')
        color = data.get('color')
        infill_percentage = data.get('infill_percentage', 20)
        painting = data.get('painting', False)
        electroplating = data.get('electroplating', False)
        scale = data.get('scale', 1.0)
        quality = data.get('quality', '0.2mm - 0.4mm Nozzle (Default)')
        file_description = data.get('file_description', '')
        # Validate material and color for print_type
        if not (print_type and material and color):
            return jsonify({'error': 'Please fill all required fields (Technology, Material, Color, Infill)'}), 400
        if print_type not in MATERIAL_CONFIG or material not in MATERIAL_CONFIG[print_type]:
            return jsonify({'error': 'Invalid material for selected technology'}), 400
        if color not in MATERIAL_CONFIG[print_type][material]:
            return jsonify({'error': 'Invalid color for selected material'}), 400
        try:
            infill_percentage = int(infill_percentage)
            scale = float(scale)
            if not (0 <= infill_percentage <= 100 and 0.1 <= scale <= 10):
                return jsonify({'error': 'Infill percentage must be between 0 and 100, scale between 0.1 and 10'}), 400
        except ValueError:
            return jsonify({'error': 'Invalid infill percentage or scale'}), 400
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500
        cursor = connection.cursor()
        cursor.execute('''
            UPDATE project_files 
            SET print_type = %s, material = %s, color = %s, infill_percentage = %s, 
                painting = %s, electroplating = %s, scale = %s, is_configured = TRUE, quality = %s, file_description = %s
            WHERE file_id = %s AND project_id IN (
                SELECT project_id FROM projects WHERE user_id = %s
            )
        ''', (print_type, material, color, infill_percentage, painting, electroplating, scale, quality, file_description, file_id, session['user_id']))
        connection.commit()
        cursor.close()
        connection.close()
        return jsonify({'success': True}), 200
    except Exception as e:
        logger.error(f"Error in configure_file: {str(e)}")
        return jsonify({'error': 'Failed to configure file'}), 500

@app.route('/api/submit-quote-request', methods=['POST'])
def submit_quote_request():
    try:
        if 'user_id' not in session:
            return jsonify({'error': 'Authentication required'}), 401
        data = request.get_json()
        project_id = data.get('project_id')
        project_name = data.get('project_name')
        purpose = data.get('purpose')
        description = data.get('description')
        consultation = data.get('consultation', False)
        file_configs = data.get('file_configs', [])
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500
        cursor = connection.cursor()
        for config in file_configs:
            file_id = config.get('id')
            print_type = config.get('print_type')
            material = config.get('material')
            color = config.get('color')
            infill_percentage = config.get('infill_percentage', 20)
            painting = config.get('painting', False)
            electroplating = config.get('electroplating', False)
            scale = config.get('scale', 1.0)
            quality = config.get('quality', '0.2mm - 0.4mm Nozzle (Default)')
            file_description = config.get('file_description', '')
            # Validate material and color for print_type
            if not all([file_id, print_type, material, color]):
                continue
            if print_type not in MATERIAL_CONFIG or material not in MATERIAL_CONFIG[print_type]:
                continue
            if color not in MATERIAL_CONFIG[print_type][material]:
                continue
            try:
                infill_percentage = int(infill_percentage)
                scale = float(scale)
                if not (0 <= infill_percentage <= 100 and 0.1 <= scale <= 10):
                    continue
            except ValueError:
                continue
            cursor.execute('''
                UPDATE project_files 
                SET print_type = %s, material = %s, color = %s, infill_percentage = %s, 
                    painting = %s, electroplating = %s, scale = %s, is_configured = TRUE, quality = %s, file_description = %s
                WHERE file_id = %s AND project_id = %s
            ''', (print_type, material, color, infill_percentage, painting, electroplating, scale, quality, file_description, file_id, project_id))
        cursor.execute('''
            SELECT COUNT(*) as total, SUM(is_configured) as configured
            FROM project_files WHERE project_id = %s
        ''', (project_id,))
        result = cursor.fetchone()
        if result[0] != result[1]:
            connection.rollback()
            cursor.close()
            connection.close()
            return jsonify({'error': 'Some files are not configured'}), 400
        cursor.execute('UPDATE projects SET status = "uploaded", project_name = %s, purpose = %s, description = %s, consultation = %s WHERE project_id = %s AND user_id = %s', 
                      (project_name, purpose, description, consultation, project_id, session['user_id']))
        connection.commit()
        cursor.close()
        connection.close()
        return jsonify({'success': True}), 200
    except Exception as e:
        logger.error(f"Error in submit_quote_request: {str(e)}")
        return jsonify({'error': 'Failed to submit quote request'}), 500

@app.route('/api/delete-file', methods=['POST'])
def delete_file():
    try:
        if 'user_id' not in session:
            return jsonify({'error': 'Authentication required'}), 401
        
        data = request.get_json()
        file_id = data.get('file_id')
        
        if not file_id:
            return jsonify({'error': 'Missing file_id'}), 400
        
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = connection.cursor()
        
        # Get file info and verify ownership
        cursor.execute('''
            SELECT pf.file_path, pf.cloud_file_path, pf.is_cloud_stored, pf.project_id
            FROM project_files pf
            JOIN projects p ON pf.project_id = p.project_id
            WHERE pf.file_id = %s AND p.user_id = %s
        ''', (file_id, session['user_id']))
        
        file_info = cursor.fetchone()
        if not file_info:
            cursor.close()
            connection.close()
            return jsonify({'error': 'File not found or unauthorized'}), 404
        
        file_path, cloud_file_path, is_cloud_stored, project_id = file_info
        
        # Delete from database first
        cursor.execute('DELETE FROM project_files WHERE file_id = %s', (file_id,))
        
        # Update project file count
        cursor.execute('SELECT COUNT(*) FROM project_files WHERE project_id = %s', (project_id,))
        new_file_count = cursor.fetchone()[0]
        cursor.execute('UPDATE projects SET file_count = %s WHERE project_id = %s', (new_file_count, project_id))
        
        connection.commit()
        cursor.close()
        connection.close()
        
        # Try to delete physical files (optional cleanup)
        try:
            if is_cloud_stored and cloud_file_path and CLOUD_STORAGE_ENABLED and cloud_storage:
                cloud_storage.delete_file(cloud_file_path)
            elif file_path and os.path.exists(file_path):
                os.remove(file_path)
        except Exception as e:
            logger.warning(f"Failed to delete physical file: {e}")
        
        return jsonify({'success': True}), 200
        
    except Exception as e:
        logger.error(f"Error in delete_file: {str(e)}")
        return jsonify({'error': 'Failed to delete file'}), 500

@app.route('/api/dashboard-stats', methods=['GET'])
def get_dashboard_stats():
    """Get dashboard statistics for user - includes all projects regardless of configuration status"""
    try:
        if 'user_id' not in session:
            return jsonify({'error': 'Authentication required'}), 401

        user_id = session['user_id']
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = connection.cursor()
        
        # Total projects (only fully configured active projects - same as /api/projects)
        cursor.execute('''
            SELECT COUNT(DISTINCT p.project_id) as total_projects
            FROM projects p
            LEFT JOIN project_files pf ON p.project_id = pf.project_id
            WHERE p.user_id = %s AND (p.is_deleted = 0 OR p.is_deleted IS NULL)
            GROUP BY p.project_id
            HAVING COUNT(pf.file_id) > 0 AND COUNT(pf.file_id) = SUM(CASE WHEN pf.is_configured = 1 THEN 1 ELSE 0 END)
        ''', (user_id,))
        result = cursor.fetchall()
        total_projects = len(result) if result else 0
        
        # Active orders (projects in approved, printing status)
        cursor.execute('''
            SELECT COUNT(*) as active_orders
            FROM projects 
            WHERE user_id = %s AND status IN ('approved', 'printing') AND (is_deleted = 0 OR is_deleted IS NULL)
        ''', (user_id,))
        active_orders = cursor.fetchone()[0]
        
        # Completed projects (includes both completed and delivered statuses)
        cursor.execute('''
            SELECT COUNT(*) as completed_projects
            FROM projects 
            WHERE user_id = %s AND status IN ('completed', 'delivered') AND (is_deleted = 0 OR is_deleted IS NULL)
        ''', (user_id,))
        completed_projects = cursor.fetchone()[0]
        
        # Delivered projects
        cursor.execute('''
            SELECT COUNT(*) as delivered_projects
            FROM projects 
            WHERE user_id = %s AND status = 'delivered' AND (is_deleted = 0 OR is_deleted IS NULL)
        ''', (user_id,))
        delivered_projects = cursor.fetchone()[0]
        
        cursor.close()
        connection.close()
        
        return jsonify({
            'total_projects': total_projects,
            'active_orders': active_orders,
            'completed_projects': completed_projects,
            'delivered_projects': delivered_projects
        }), 200
        
    except Exception as e:
        logger.error(f"Error in get_dashboard_stats: {str(e)}")
        return jsonify({'error': 'Failed to fetch dashboard stats'}), 500

@app.route('/api/projects', methods=['GET'])
def get_user_projects():
    try:
        if 'user_id' not in session:
            return jsonify({'error': 'Authentication required'}), 401

        user_id = session['user_id']

        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = connection.cursor()
        # Filter out deleted projects (is_deleted = 0 or NULL means active)
        cursor.execute('''
            SELECT p.*, 
                   GROUP_CONCAT(CONCAT(
                       pf.filename, ':', pf.is_configured, ':', pf.file_id, ':',
                       pf.dimensions, ':', pf.volume, ':', COALESCE(pf.material, ''), ':',
                       COALESCE(pf.color, ''), ':', COALESCE(pf.print_type, ''), ':',
                       COALESCE(pf.scale, 1.0), ':', pf.infill_percentage, ':',
                       COALESCE(pf.post_processing, '{}'), ':', pf.file_type, ':', pf.file_size,
                       ':', COALESCE(pf.quality, ''), ':', COALESCE(pf.file_description, '')
                   ) SEPARATOR '|') as files
            FROM projects p
            LEFT JOIN project_files pf ON p.project_id = pf.project_id
            WHERE p.user_id = %s AND (p.is_deleted = 0 OR p.is_deleted IS NULL)
            GROUP BY p.project_id
            ORDER BY p.created_at DESC
        ''', (user_id,))

        projects = cursor.fetchall()
        cursor.close()
        connection.close()

        projects_list = []
        for project in projects:
            files_info = []
            all_files_configured = True  # Track if all files are configured
            files_col = project[-1]  # 'files' is always the last column
            if files_col:
                if isinstance(files_col, bytes):
                    files_col = files_col.decode('utf-8')
                for file_info in files_col.split('|'):
                    parts = file_info.split(':')
                    if len(parts) >= 22:
                        is_configured = parts[7] == '1'
                        if not is_configured:
                            all_files_configured = False
                        
                        try:
                            dimensions = safe_json_loads(parts[16]) if parts[16] else {'x': 0, 'y': 0, 'z': 0}
                        except Exception:
                            dimensions = {'x': 0, 'y': 0, 'z': 0}
                        try:
                            volume = float(parts[17]) if parts[17] else 0.0
                        except Exception:
                            volume = 0.0
                        try:
                            post_processing = safe_json_loads(parts[15]) if parts[15] else {}
                        except Exception:
                            post_processing = {}
                        files_info.append({
                            'id': parts[0],
                            'file_id': parts[1],
                            'project_id': parts[2],
                            'filename': parts[3],
                            'file_path': parts[4],
                            'file_size': int(parts[5]) if parts[5] else 0,
                            'file_type': parts[6],
                            'is_configured': is_configured,
                            'print_type': parts[8] or None,
                            'material': parts[9] or None,
                            'color': parts[10] or None,
                            'infill_percentage': int(parts[11]) if parts[11] else 20,
                            'scale': float(parts[12]) if parts[12] else 1.0,
                            'painting': parts[13] == '1',
                            'electroplating': parts[14] == '1',
                            'post_processing': post_processing,
                            'dimensions': dimensions,
                            'volume': volume,
                            'created_at': parts[18] if parts[18] else '',
                            'updated_at': parts[19] if parts[19] else '',
                            'quality': parts[20] or '',
                            'file_description': parts[21] or '',
                        })
            
            # Only add project to active projects if all files are configured
            if all_files_configured and files_info:  # Also ensure project has files
                projects_list.append({
                    'project_id': project[0],
                    'project_name': project[2],
                    'file_count': project[3],
                    'description': project[4],
                    'purpose': project[5],
                    'consultation': project[6],
                    'amount': float(project[7]) if project[7] else 0.0,
                    'status': project[8],
                    'created_at': project[9].isoformat() if hasattr(project[9], 'isoformat') else str(project[9]),
                    'files': files_info
                })
        return jsonify({'projects': projects_list}), 200
    except Exception as e:
        logger.error(f"Error in get_user_projects: {str(e)}")
        return jsonify({'error': 'Failed to fetch projects'}), 500

@app.route('/api/all-projects', methods=['GET'])
def get_all_user_projects():
    """
    Get all projects for user (including those without submitted quotes)
    This includes configured projects that haven't been submitted yet
    """
    try:
        if 'user_id' not in session:
            return jsonify({'error': 'Authentication required'}), 401

        user_id = session['user_id']
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = connection.cursor()
        # Get all projects (including those without quotes) but exclude deleted ones
        cursor.execute('''
            SELECT p.*, 
                   GROUP_CONCAT(CONCAT(
                       pf.filename, ':', pf.is_configured, ':', pf.file_id, ':',
                       pf.dimensions, ':', pf.volume, ':', COALESCE(pf.material, ''), ':',
                       COALESCE(pf.color, ''), ':', COALESCE(pf.print_type, ''), ':',
                       COALESCE(pf.scale, 1.0), ':', pf.infill_percentage, ':',
                       COALESCE(pf.post_processing, '{}'), ':', pf.file_type, ':', pf.file_size,
                       ':', COALESCE(pf.quality, ''), ':', COALESCE(pf.file_description, '')
                   ) SEPARATOR '|') as files
            FROM projects p
            LEFT JOIN project_files pf ON p.project_id = pf.project_id
            WHERE p.user_id = %s AND (p.is_deleted = 0 OR p.is_deleted IS NULL)
            GROUP BY p.project_id
            ORDER BY p.created_at DESC
        ''', (user_id,))

        projects = cursor.fetchall()
        cursor.close()
        connection.close()

        projects_list = []
        for project in projects:
            files_info = []
            all_files_configured = True  # Track if all files are configured
            files_col = project[-1]  # 'files' is always the last column
            if files_col:
                if isinstance(files_col, bytes):
                    files_col = files_col.decode('utf-8')
                for file_info in files_col.split('|'):
                    parts = file_info.split(':')
                    if len(parts) >= 15:
                        is_configured = parts[1] == '1'
                        if not is_configured:
                            all_files_configured = False
                        
                        try:
                            dimensions = safe_json_loads(parts[3]) if parts[3] else {'x': 0, 'y': 0, 'z': 0}
                        except Exception:
                            dimensions = {'x': 0, 'y': 0, 'z': 0}
                        try:
                            volume = float(parts[4]) if parts[4] else 0.0
                        except Exception:
                            volume = 0.0
                        try:
                            post_processing = safe_json_loads(parts[10]) if parts[10] else {}
                        except Exception:
                            post_processing = {}
                        files_info.append({
                            'filename': parts[0],
                            'is_configured': is_configured,
                            'file_id': parts[2],
                            'dimensions': dimensions,
                            'volume': volume,
                            'material': parts[5] or None,
                            'color': parts[6] or None,
                            'print_type': parts[7] or None,
                            # Safely convert scale to float, default to 1.0 if not possible
                            'scale': None,
                            # Try to convert scale to float, handle non-numeric values
                            **({'scale': float(parts[8])} if parts[8] and parts[8].replace('.', '', 1).isdigit() else {'scale': 1.0}),
                            # Safely convert infill_percentage to int, default to 20 if not possible
                            'infill_percentage': None,
                            **({'infill_percentage': int(parts[9])} if parts[9] and parts[9].isdigit() else {'infill_percentage': 20}),
                            'post_processing': post_processing,
                            'file_type': parts[11],
                            # Safely convert file_size to int, default to 0 if not possible
                            'file_size': None,
                            **({'file_size': int(parts[12])} if parts[12] and parts[12].isdigit() else {'file_size': 0}),
                            'quality': parts[13] or '',
                            'file_description': parts[14] or '',
                        })
            
            # Only add project to active projects if all files are configured
            if all_files_configured and files_info:  # Also ensure project has files
                projects_list.append({
                    'project_id': project[0],
                    'project_name': project[2],
                    'file_count': project[3],
                    'description': project[4],
                    'purpose': project[5],
                    'consultation': project[6],
                    'amount': float(project[7]) if project[7] else 0.0,
                    'status': project[8],
                    'created_at': project[9].isoformat() if hasattr(project[9], 'isoformat') else str(project[9]),
                    'files': files_info
                })
        
        return jsonify({'projects': projects_list}), 200
    except Exception as e:
        logger.error(f"Error in get_all_user_projects: {str(e)}")
        return jsonify({'error': 'Failed to fetch all projects'}), 500

@app.route('/api/project-history', methods=['GET'])
def get_project_history():
    try:
        if 'user_id' not in session:
            return jsonify({'error': 'Authentication required'}), 401
        user_id = session['user_id']
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500
        cursor = connection.cursor()
        # Auto-delete projects deleted > 15 days ago
        cursor.execute('DELETE FROM projects WHERE is_deleted=1 AND deleted_at IS NOT NULL AND deleted_at < %s', (datetime.now() - timedelta(days=15),))
        connection.commit()
        cursor.execute('''
            SELECT p.*, 
                   GROUP_CONCAT(CONCAT(
                       pf.filename, ':', pf.is_configured, ':', pf.file_id, ':',
                       pf.dimensions, ':', pf.volume, ':', COALESCE(pf.material, ''), ':',
                       COALESCE(pf.color, ''), ':', COALESCE(pf.print_type, ''), ':',
                       COALESCE(pf.scale, 1.0), ':', pf.infill_percentage, ':',
                       COALESCE(pf.post_processing, '{}'), ':', pf.file_type, ':', pf.file_size,
                       ':', COALESCE(pf.quality, ''), ':', COALESCE(pf.file_description, '')
                   ) SEPARATOR '|') as files
            FROM projects p
            LEFT JOIN project_files pf ON p.project_id = pf.project_id
            WHERE p.user_id = %s AND p.is_deleted = 1
            GROUP BY p.project_id
            ORDER BY p.deleted_at DESC
        ''', (user_id,))
        projects = cursor.fetchall()
        cursor.close()
        connection.close()
        projects_list = []
        for project in projects:
            files_info = []
            files_col = project[-1]
            if files_col:
                if isinstance(files_col, bytes):
                    files_col = files_col.decode('utf-8')
                for file_info in files_col.split('|'):
                    parts = file_info.split(':')
                    if len(parts) >= 22:
                        try:
                            dimensions = safe_json_loads(parts[16]) if parts[16] else {'x': 0, 'y': 0, 'z': 0}
                        except Exception:
                            dimensions = {'x': 0, 'y': 0, 'z': 0}
                        try:
                            volume = float(parts[17]) if parts[17] else 0.0
                        except Exception:
                            volume = 0.0
                        try:
                            post_processing = safe_json_loads(parts[15]) if parts[15] else {}
                        except Exception:
                            post_processing = {}
                        files_info.append({
                            'id': parts[0],
                            'file_id': parts[1],
                            'project_id': parts[2],
                            'filename': parts[3],
                            'file_path': parts[4],
                            'file_size': int(parts[5]) if parts[5] else 0,
                            'file_type': parts[6],
                            'is_configured': parts[7] == '1',
                            'print_type': parts[8] or None,
                            'material': parts[9] or None,
                            'color': parts[10] or None,
                            'infill_percentage': int(parts[11]) if parts[11] else 20,
                            'scale': float(parts[12]) if parts[12] else 1.0,
                            'painting': parts[13] == '1',
                            'electroplating': parts[14] == '1',
                            'post_processing': post_processing,
                            'dimensions': dimensions,
                            'volume': volume,
                            'created_at': parts[18] if parts[18] else '',
                            'updated_at': parts[19] if parts[19] else '',
                            'quality': parts[20] or '',
                            'file_description': parts[21] or '',
                        })
            projects_list.append({
                'project_id': project[0],
                'project_name': project[2],
                'file_count': project[3],
                'description': project[4],
                'purpose': project[5],
                'consultation': project[6],
                'amount': float(project[7]) if project[7] else 0.0,
                'status': project[8],
                'created_at': project[9].isoformat() if hasattr(project[9], 'isoformat') else str(project[9]),
                'deleted_at': project[11].isoformat() if hasattr(project[11], 'isoformat') else str(project[11]),
                'files': files_info if files_info else []
            })
        return jsonify({'projects': projects_list}), 200
    except Exception as e:
        logger.error(f"Error in get_project_history: {str(e)}")
        return jsonify({'error': 'Failed to fetch project history'}), 500

@app.route('/api/project-action-history/<project_id>', methods=['GET'])
def get_project_action_history(project_id):
    """Get the action history for a specific project"""
    try:
        if 'user_id' not in session:
            return jsonify({'error': 'Authentication required'}), 401
        
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = connection.cursor()
        
        # Verify project belongs to user
        cursor.execute('SELECT project_id FROM projects WHERE project_id = %s AND user_id = %s', (project_id, session['user_id']))
        if not cursor.fetchone():
            cursor.close()
            connection.close()
            return jsonify({'error': 'Project not found'}), 404
        
        # Get project action history
        cursor.execute('''
            SELECT ph.*, u.name as performed_by_name
            FROM project_history ph
            LEFT JOIN users u ON ph.performed_by = u.user_id
            WHERE ph.project_id = %s
            ORDER BY ph.created_at DESC
        ''', (project_id,))
        
        history_records = cursor.fetchall()
        cursor.close()
        connection.close()
        
        history_list = []
        for record in history_records:
            history_list.append({
                'id': record[0],
                'project_id': record[1],
                'user_id': record[2],
                'action': record[3],
                'old_status': record[4],
                'new_status': record[5],
                'description': record[6],
                'metadata': record[7],
                'performed_by': record[8],
                'performed_by_name': record[10] if len(record) > 10 else record[8],
                'created_at': record[9].isoformat() if hasattr(record[9], 'isoformat') else str(record[9])
            })
        
        return jsonify({'history': history_list}), 200
    except Exception as e:
        logger.error(f"Error in get_project_action_history: {str(e)}")
        return jsonify({'error': 'Failed to fetch project action history'}), 500

@app.route('/api/delete-project', methods=['POST'])
def delete_project():
    try:
        if 'user_id' not in session:
            return jsonify({'error': 'Authentication required'}), 401
        data = request.get_json()
        project_id = data.get('project_id')
        if not project_id:
            return jsonify({'error': 'Missing project_id'}), 400
        
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = connection.cursor()
        
        # Get current project status before deletion
        cursor.execute('SELECT status FROM projects WHERE project_id=%s AND user_id=%s', (project_id, session['user_id']))
        project_result = cursor.fetchone()
        
        if not project_result:
            cursor.close()
            connection.close()
            return jsonify({'error': 'Project not found'}), 404
        
        current_status = project_result[0]
        
        # Prevent deletion if project is paid, printing, or in production
        # Allow deletion for: uploaded, approved (before payment), completed, shipped, delivered
        non_deletable_statuses = ['paid', 'printing']
        if current_status in non_deletable_statuses:
            cursor.close()
            connection.close()
            return jsonify({
                'error': 'Cannot delete project during production phase',
                'message': f'Project is currently {current_status} and cannot be deleted. Deletion will be available once the project is completed.'
            }), 400
        
        # Update project to deleted status
        cursor.execute('UPDATE projects SET is_deleted=1, deleted_at=%s WHERE project_id=%s AND user_id=%s', (datetime.now(), project_id, session['user_id']))
        connection.commit()
        cursor.close()
        connection.close()
        
        # Add to project history
        add_project_history(
            project_id=project_id,
            user_id=session['user_id'],
            action='deleted',
            old_status=current_status,
            new_status='deleted',
            description='Project moved to trash',
            performed_by=session['user_id']
        )
        
        return jsonify({'success': True}), 200
    except Exception as e:
        logger.error(f"Error in delete_project: {str(e)}")
        return jsonify({'error': 'Failed to delete project'}), 500

@app.route('/api/restore-project', methods=['POST'])
def restore_project():
    try:
        if 'user_id' not in session:
            return jsonify({'error': 'Authentication required'}), 401
        data = request.get_json()
        project_id = data.get('project_id')
        if not project_id:
            return jsonify({'error': 'Missing project_id'}), 400
        
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = connection.cursor()
        
        # Get project info before restoration
        cursor.execute('SELECT status FROM projects WHERE project_id=%s AND user_id=%s AND is_deleted=1', (project_id, session['user_id']))
        project_result = cursor.fetchone()
        
        if not project_result:
            cursor.close()
            connection.close()
            return jsonify({'error': 'Deleted project not found'}), 404
        
        # Restore project
        cursor.execute('UPDATE projects SET is_deleted=0, deleted_at=NULL WHERE project_id=%s AND user_id=%s', (project_id, session['user_id']))
        connection.commit()
        cursor.close()
        connection.close()
        
        # Add to project history
        add_project_history(
            project_id=project_id,
            user_id=session['user_id'],
            action='restored',
            old_status='deleted',
            new_status=project_result[0],
            description='Project restored from trash',
            performed_by=session['user_id']
        )
        
        return jsonify({'success': True}), 200
    except Exception as e:
        logger.error(f"Error in restore_project: {str(e)}")
        return jsonify({'error': 'Failed to restore project'}), 500

@app.route('/api/hard-delete-project', methods=['POST'])
def hard_delete_project():
    try:
        if 'user_id' not in session:
            return jsonify({'error': 'Authentication required'}), 401
        data = request.get_json()
        project_id = data.get('project_id')
        if not project_id:
            return jsonify({'error': 'Missing project_id'}), 400
        
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500
        
        cursor = connection.cursor()
        
        # Get project info and files before permanent deletion
        cursor.execute('SELECT project_name, status FROM projects WHERE project_id=%s AND user_id=%s AND is_deleted=1', (project_id, session['user_id']))
        project_result = cursor.fetchone()
        
        if not project_result:
            cursor.close()
            connection.close()
            return jsonify({'error': 'Deleted project not found'}), 404
        
        project_name = project_result[0]
        
        # Get cloud files to delete
        cursor.execute('''
            SELECT cloud_file_path, is_cloud_stored, file_path 
            FROM project_files 
            WHERE project_id=%s
        ''', (project_id,))
        files_to_delete = cursor.fetchall()
        
        # Delete cloud files first
        cloud_delete_errors = []
        for cloud_file_path, is_cloud_stored, local_file_path in files_to_delete:
            try:
                if is_cloud_stored and cloud_file_path and CLOUD_STORAGE_ENABLED and cloud_storage:
                    success = cloud_storage.delete_file(cloud_file_path)
                    if not success:
                        cloud_delete_errors.append(cloud_file_path)
                        logger.warning(f"Failed to delete cloud file: {cloud_file_path}")
                
                # Also try to delete local files if they exist
                if local_file_path and os.path.exists(local_file_path):
                    try:
                        os.remove(local_file_path)
                        logger.info(f"Deleted local file: {local_file_path}")
                    except Exception as e:
                        logger.warning(f"Failed to delete local file {local_file_path}: {e}")
                        
            except Exception as e:
                logger.error(f"Error deleting files for project {project_id}: {e}")
                cloud_delete_errors.append(cloud_file_path or local_file_path)
        
        # Add to project history before permanent deletion
        delete_description = f'Project "{project_name}" permanently deleted'
        if cloud_delete_errors:
            delete_description += f' (Note: {len(cloud_delete_errors)} cloud files could not be deleted)'
            
        add_project_history(
            project_id=project_id,
            user_id=session['user_id'],
            action='permanently_deleted',
            old_status='deleted',
            new_status='permanently_deleted',
            description=delete_description,
            performed_by=session['user_id']
        )
        
        # Permanently delete project files and project from database
        cursor.execute('DELETE FROM project_files WHERE project_id=%s', (project_id,))
        cursor.execute('DELETE FROM projects WHERE project_id=%s AND user_id=%s AND is_deleted=1', (project_id, session['user_id']))
        
        connection.commit()
        cursor.close()
        connection.close()
        
        response_data = {'success': True}
        if cloud_delete_errors:
            response_data['warning'] = f'{len(cloud_delete_errors)} cloud files could not be deleted'
            response_data['failed_files'] = cloud_delete_errors
        
        return jsonify(response_data), 200
        
    except Exception as e:
        logger.error(f"Error in hard_delete_project: {str(e)}")
        return jsonify({'error': 'Failed to permanently delete project'}), 500

@app.route('/api/project-files', methods=['GET'])
def get_project_files():
    project_id = request.args.get('project_id')
    if not project_id:
        return jsonify({'error': 'Missing project_id'}), 400
    connection = get_db_connection()
    if not connection:
        return jsonify({'error': 'Database connection failed'}), 500
    cursor = connection.cursor()
    cursor.execute('''
        SELECT id, file_id, project_id, filename, file_path, file_size, file_type, is_configured, print_type, material, color, infill_percentage, scale, painting, electroplating, post_processing, dimensions, volume, created_at, updated_at, quality, file_description
        FROM project_files WHERE project_id = %s
    ''', (project_id,))
    files = cursor.fetchall()
    cursor.close()
    connection.close()
    files_list = []
    for f in files:
        try:
            post_processing = safe_json_loads(f[15]) if f[15] else {}
        except Exception:
            post_processing = {}
        try:
            dimensions = safe_json_loads(f[16]) if f[16] else {'x': 0, 'y': 0, 'z': 0}
        except Exception:
            dimensions = {'x': 0, 'y': 0, 'z': 0}
        files_list.append({
            'id': f[0],
            'file_id': f[1],
            'project_id': f[2],
            'filename': f[3],
            'file_path': f[4],
            'file_size': f[5],
            'file_type': f[6],
            'is_configured': bool(f[7]),
            'print_type': f[8],
            'material': f[9],
            'color': f[10],
            'infill_percentage': f[11],
            'scale': f[12],
            'painting': bool(f[13]),
            'electroplating': bool(f[14]),
            'post_processing': post_processing,
            'dimensions': dimensions,
            'volume': f[17],
            'created_at': str(f[18]),
            'updated_at': str(f[19]),
            'quality': f[20],
            'file_description': f[21]
        })
    return jsonify({'files': files_list}), 200

@app.route('/api/get-quote-amount', methods=['GET'])
def get_quote_amount():
    project_id = request.args.get('project_id')
    connection = get_db_connection()
    cursor = connection.cursor()
    cursor.execute('SELECT amount, user_id FROM projects WHERE project_id = %s', (project_id,))
    result = cursor.fetchone()
    cursor.close()
    connection.close()
    if result:
        return jsonify({'quote_price': float(result[0]), 'user_id': result[1]}), 200
    return jsonify({'error': 'Not found'}), 404

# Example admin endpoint to update quote price and send email (pseudo, adapt as needed)
@app.route('/api/admin/update-quote', methods=['POST'])
def admin_update_quote():
    data = request.get_json()
    project_id = data.get('project_id')
    quote_price = data.get('quote_price')
    connection = get_db_connection()
    cursor = connection.cursor()
    cursor.execute('UPDATE projects SET quote_price = %s, status = "quoted" WHERE project_id = %s', (quote_price, project_id))
    # Fetch user email
    cursor.execute('SELECT u.email, p.project_name FROM users u JOIN projects p ON u.user_id = p.user_id WHERE p.project_id = %s', (project_id,))
    user = cursor.fetchone()
    connection.commit()
    cursor.close()
    connection.close()
    if user:
        email, project_name = user
        # Send quote email (implement send_quote_email as needed)
        try:
            send_quote_email(email, project_name, quote_price)
        except Exception as e:
            print('Failed to send email:', e)
    return jsonify({'success': True}), 200

@app.route('/api/create-razorpay-order', methods=['POST'])
def create_razorpay_order():
    data = request.get_json()
    project_id = data.get('project_id')
    amount = data.get('amount')
    if not project_id or not amount:
        return jsonify({'error': 'Missing project_id or amount'}), 400
    # Create order in Razorpay
    order = razorpay_client.order.create({
        'amount': int(float(amount) * 100),
        'currency': 'INR',
        'payment_capture': 1,
        'notes': {'project_id': project_id}
    })
    # Store order in DB (optional, for tracking)
    connection = get_db_connection()
    cursor = connection.cursor()
    cursor.execute('''INSERT INTO payments (payment_id, order_id, project_id, amount, status, razorpay_order_id, created_at) VALUES (%s, %s, %s, %s, %s, %s, NOW())''',
        (order['id'], order['id'], project_id, amount, 'created', order['id']))
    connection.commit()
    cursor.close()
    connection.close()
    return jsonify({'order_id': order['id'], 'amount': amount, 'currency': 'INR', 'key_id': RAZORPAY_KEY_ID})

@app.route('/api/payment-success', methods=['POST'])
def payment_success():
    data = request.get_json()
    project_id = data.get('project_id')
    razorpay_payment_id = data.get('razorpay_payment_id')
    razorpay_order_id = data.get('razorpay_order_id')
    razorpay_signature = data.get('razorpay_signature')
    if not all([project_id, razorpay_payment_id, razorpay_order_id, razorpay_signature]):
        return jsonify({'error': 'Missing payment details'}), 400
    # Verify signature
    try:
        params_dict = {
            'razorpay_order_id': razorpay_order_id,
            'razorpay_payment_id': razorpay_payment_id,
            'razorpay_signature': razorpay_signature
        }
        razorpay_client.utility.verify_payment_signature(params_dict)
    except Exception as e:
        return jsonify({'error': 'Signature verification failed', 'details': str(e)}), 400
    # Update payment and project status
    connection = get_db_connection()
    cursor = connection.cursor()
    cursor.execute('''UPDATE payments SET status=%s, razorpay_payment_id=%s, razorpay_signature=%s, updated_at=NOW() WHERE order_id=%s''',
        ('paid', razorpay_payment_id, razorpay_signature, razorpay_order_id))
    cursor.execute('''UPDATE projects SET status='paid' WHERE project_id=%s''', (project_id,))
    # Add UB Coins to user
    cursor.execute('SELECT user_id, amount FROM projects WHERE project_id=%s', (project_id,))
    project = cursor.fetchone()
    if project:
        user_id, amount = project
        coins_earned = int(float(amount) // 100)
        cursor.execute('UPDATE users SET ub_coins = ub_coins + %s WHERE user_id = %s', (coins_earned, user_id))
    connection.commit()
    cursor.close()
    connection.close()
    return jsonify({'success': True})

@app.route('/api/razorpay-webhook', methods=['POST'])
def razorpay_webhook():
    webhook_secret = 'unbound3d_webhook_secret'  # Set this in Razorpay dashboard and here
    import hmac, hashlib
    payload = request.data
    signature = request.headers.get('X-Razorpay-Signature')
    if not signature:
        return 'Signature missing', 400
    expected_signature = hmac.new(webhook_secret.encode(), payload, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected_signature, signature):
        return 'Invalid signature', 400
    event = request.json
    # Handle payment events
    if event['event'] == 'payment.captured':
        payment_id = event['payload']['payment']['entity']['id']
        order_id = event['payload']['payment']['entity']['order_id']
        status = event['payload']['payment']['entity']['status']
        connection = get_db_connection()
        cursor = connection.cursor()
        cursor.execute('''UPDATE payments SET status=%s, updated_at=NOW() WHERE order_id=%s''', (status, order_id))
        connection.commit()
        cursor.close()
        connection.close()
    return '', 200

@app.route('/api/payment-cancelled', methods=['POST'])
def payment_cancelled():
    data = request.get_json()
    project_id = data.get('project_id')
    if not project_id:
        return jsonify({'error': 'Missing project_id'}), 400
    connection = get_db_connection()
    if not connection:
        return jsonify({'error': 'Database connection failed'}), 500
    cursor = connection.cursor()
    # Only update if status is 'approved' (i.e., payment was expected)
    # Do not change status to 'declined' if already 'paid'
    cursor.execute('UPDATE projects SET status = %s WHERE project_id = %s AND status = %s', ('declined', project_id, 'approved'))
    connection.commit()
    cursor.close()
    connection.close()
    return jsonify({'success': True}), 200

@app.route('/api/orders', methods=['GET'])
def get_orders():
    """Get all orders for the authenticated user"""
    try:
        if 'user_id' not in session:
            return jsonify({'error': 'Authentication required'}), 401

        user_id = session['user_id']
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = connection.cursor(dictionary=True)
        
        # Get orders from projects with status 'approved' or other order-related statuses
        cursor.execute('''
            SELECT p.project_id, p.project_name, p.amount, p.created_at, p.updated_at,
                   p.description, p.purpose, p.consultation, p.file_count,
                   p.updated_at as payment_date,
                   CASE 
                       WHEN p.status = 'approved' THEN 'paid'
                       WHEN p.status = 'paid' THEN 'processing'
                       WHEN p.status = 'printing' THEN 'printing' 
                       WHEN p.status = 'completed' THEN 'completed'
                       WHEN p.status = 'shipped' THEN 'shipped'
                       WHEN p.status = 'delivered' THEN 'delivered'
                       ELSE p.status
                   END as status
            FROM projects p
            WHERE p.user_id = %s 
            AND p.status IN ('approved', 'paid', 'printing', 'completed', 'shipped', 'delivered')
            ORDER BY p.updated_at DESC
        ''', (user_id,))

        orders = cursor.fetchall()
        cursor.close()
        connection.close()

        # Convert datetime objects to strings
        for order in orders:
            if order['created_at']:
                order['created_at'] = order['created_at'].isoformat() if hasattr(order['created_at'], 'isoformat') else str(order['created_at'])
            if order['updated_at']:
                order['updated_at'] = order['updated_at'].isoformat() if hasattr(order['updated_at'], 'isoformat') else str(order['updated_at'])
            if order['payment_date']:
                order['payment_date'] = order['payment_date'].isoformat() if hasattr(order['payment_date'], 'isoformat') else str(order['payment_date'])

        return jsonify({'orders': orders}), 200
    except Exception as e:
        logger.error(f"Error in get_orders: {str(e)}")
        return jsonify({'error': 'Failed to fetch orders'}), 500

@app.route('/api/project-details', methods=['GET'])
def get_project_details():
    """Get detailed information about a specific project"""
    try:
        if 'user_id' not in session:
            return jsonify({'error': 'Authentication required'}), 401

        project_id = request.args.get('project_id')
        if not project_id:
            return jsonify({'error': 'Missing project_id parameter'}), 400

        user_id = session['user_id']
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = connection.cursor(dictionary=True)
        
        # Get project details with files
        cursor.execute('''
            SELECT p.*, 
                   GROUP_CONCAT(CONCAT(
                       pf.filename, ':', pf.file_type, ':', pf.file_size, ':',
                       COALESCE(pf.material, ''), ':', COALESCE(pf.color, ''), ':',
                       COALESCE(pf.print_type, ''), ':', pf.is_configured
                   ) SEPARATOR '|') as files_info
            FROM projects p
            LEFT JOIN project_files pf ON p.project_id = pf.project_id
            WHERE p.project_id = %s AND p.user_id = %s
            GROUP BY p.project_id
        ''', (project_id, user_id))

        project = cursor.fetchone()
        cursor.close()
        connection.close()

        if not project:
            return jsonify({'error': 'Project not found'}), 404

        # Parse files info
        files = []
        if project['files_info']:
            for file_info in project['files_info'].split('|'):
                parts = file_info.split(':')
                if len(parts) >= 7:
                    files.append({
                        'filename': parts[0],
                        'file_type': parts[1],
                        'file_size': int(parts[2]) if parts[2] else 0,
                        'material': parts[3] or None,
                        'color': parts[4] or None,
                        'print_type': parts[5] or None,
                        'is_configured': parts[6] == '1'
                    })

        # Convert datetime objects to strings
        if project['created_at']:
            project['created_at'] = project['created_at'].isoformat() if hasattr(project['created_at'], 'isoformat') else str(project['created_at'])
        if project['updated_at']:
            project['updated_at'] = project['updated_at'].isoformat() if hasattr(project['updated_at'], 'isoformat') else str(project['updated_at'])

        project['files'] = files
        del project['files_info']  # Remove the raw concatenated string

        return jsonify({'project': project}), 200
    except Exception as e:
        logger.error(f"Error in get_project_details: {str(e)}")
        return jsonify({'error': 'Failed to fetch project details'}), 500

@app.route('/api/mark-delivered', methods=['POST'])
def mark_delivered():
    """Mark an order as delivered"""
    try:
        if 'user_id' not in session:
            return jsonify({'error': 'Authentication required'}), 401

        data = request.get_json()
        project_id = data.get('project_id')
        if not project_id:
            return jsonify({'error': 'Missing project_id'}), 400

        user_id = session['user_id']
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500

        cursor = connection.cursor()
        
        # Update project status to delivered
        cursor.execute('''
            UPDATE projects 
            SET status = 'delivered', updated_at = NOW()
            WHERE project_id = %s AND user_id = %s
        ''', (project_id, user_id))

        if cursor.rowcount == 0:
            cursor.close()
            connection.close()
            return jsonify({'error': 'Project not found or not authorized'}), 404

        connection.commit()
        cursor.close()
        connection.close()

        return jsonify({'success': True, 'message': 'Order marked as delivered'}), 200
    except Exception as e:
        logger.error(f"Error in mark_delivered: {str(e)}")
        return jsonify({'error': 'Failed to mark order as delivered'}), 500

@app.route('/api/contact-message', methods=['POST'])
def contact_message():
    data = request.get_json()
    required_fields = ['first_name', 'last_name', 'email', 'message']
    for field in required_fields:
        if field not in data or not data[field]:
            return jsonify({'error': f'{field} is required'}), 400
    contact_number = data.get('contact_number', '')
    success = insert_contact_message(
        data['first_name'],
        data['last_name'],
        data['email'],
        contact_number,
        data['message']
    )
    if success:
        return jsonify({'success': True, 'message': 'Message received!'}), 201
    else:
        return jsonify({'error': 'Failed to save message'}), 500

@app.route('/api/user-info', methods=['GET'])
def get_user_info():
    if 'user_id' not in session:
        return jsonify({'error': 'Authentication required'}), 401
    connection = get_db_connection()
    cursor = connection.cursor()
    cursor.execute('SELECT name, ub_coins FROM users WHERE user_id = %s', (session['user_id'],))
    user = cursor.fetchone()
    cursor.close()
    connection.close()
    if user:
        return jsonify({'name': user[0], 'ub_coins': user[1] if user[1] is not None else 5})
    return jsonify({'error': 'User not found'}), 404

@app.route('/api/update-file-dimensions', methods=['POST'])
def update_file_dimensions():
    try:
        data = request.get_json()
        file_id = data.get('file_id')
        if not file_id:
            return jsonify({'error': 'Missing file_id'}), 400
        connection = get_db_connection()
        if not connection:
            return jsonify({'error': 'Database connection failed'}), 500
        cursor = connection.cursor()
        cursor.execute('SELECT file_path, file_type FROM project_files WHERE file_id = %s', (file_id,))
        result = cursor.fetchone()
        if not result:
            cursor.close()
            connection.close()
            return jsonify({'error': 'File not found'}), 404
        file_path, file_type = result
        # Recalculate dimensions and volume
        from database import get_file_dimensions
        import json
        dimensions, volume = get_file_dimensions(file_path, file_type)
        cursor.execute('UPDATE project_files SET dimensions = %s, volume = %s WHERE file_id = %s', (json.dumps(dimensions), volume, file_id))
        connection.commit()
        cursor.close()
        connection.close()
        return jsonify({'success': True, 'dimensions': dimensions, 'volume': volume}), 200
    except Exception as e:
        logger.error(f"Error in update_file_dimensions: {str(e)}")
        return jsonify({'error': 'Failed to update file dimensions'}), 500

@app.route('/api/user-profile', methods=['GET'])
def get_user_profile_api():
    """Get user profile data"""
    try:
        if 'user_id' not in session:
            return jsonify({'error': 'Authentication required'}), 401

        user_id = session['user_id']
        profile_data = get_user_profile(user_id)
        
        if not profile_data:
            return jsonify({'error': 'User not found'}), 404

        # Return only the fields we need for the profile form
        result = {
            'first_name': profile_data.get('first_name', ''),
            'last_name': profile_data.get('last_name', ''),
            'email': profile_data.get('email', ''),
            'phone': profile_data.get('phone', ''),
            'address': profile_data.get('address', ''),
            'city': profile_data.get('city', ''),
            'state': profile_data.get('state', ''),
            'zip_code': profile_data.get('zip_code', ''),
            'country': profile_data.get('country', ''),
            'company': profile_data.get('company', ''),
            'job_title': profile_data.get('job_title', ''),
            'profile_photo': profile_data.get('profile_photo', '')
        }

        return jsonify({'success': True, 'profile': result}), 200

    except Exception as e:
        logger.error(f"Error in get_user_profile: {str(e)}")
        return jsonify({'error': 'Failed to get profile data'}), 500

@app.route('/api/update-profile', methods=['POST'])
def update_user_profile_api():
    """Update user profile with photo upload support"""
    try:
        if 'user_id' not in session:
            return jsonify({'error': 'Authentication required'}), 401

        user_id = session['user_id']
        
        # Get form data
        profile_data = {
            'first_name': request.form.get('firstName', '').strip(),
            'last_name': request.form.get('lastName', '').strip(),
            'email': request.form.get('email', '').strip(),
            'phone': request.form.get('phone', '').strip(),
            'address': request.form.get('address', '').strip(),
            'city': request.form.get('city', '').strip(),
            'state': request.form.get('state', '').strip(),
            'zip_code': request.form.get('zipCode', '').strip(),
            'country': request.form.get('country', '').strip(),
            'company': request.form.get('company', '').strip(),
            'job_title': request.form.get('jobTitle', '').strip()
        }

        # Handle profile photo upload
        if 'profilePhoto' in request.files:
            photo_file = request.files['profilePhoto']
            if photo_file and photo_file.filename:
                # Validate file type and size
                allowed_extensions = {'jpg', 'jpeg', 'png', 'gif', 'webp'}
                file_extension = photo_file.filename.rsplit('.', 1)[1].lower()
                
                if file_extension not in allowed_extensions:
                    return jsonify({'error': 'Invalid file type. Only JPG, PNG, GIF, WEBP are allowed'}), 400
                
                # Check file size (5MB limit)
                photo_file.seek(0, 2)  # Seek to end
                file_size = photo_file.tell()
                photo_file.seek(0)  # Reset to beginning
                
                if file_size > 5 * 1024 * 1024:  # 5MB
                    return jsonify({'error': 'File size too large. Maximum 5MB allowed'}), 400
                
                # Create clients directory if it doesn't exist
                clients_dir = os.path.join(app.config['UPLOAD_FOLDER'], 'clients')
                if not os.path.exists(clients_dir):
                    os.makedirs(clients_dir)
                
                # Generate unique filename
                import uuid
                filename = f"{user_id}_{uuid.uuid4().hex[:8]}.{file_extension}"
                file_path = os.path.join(clients_dir, filename)
                
                # Save the file
                photo_file.save(file_path)
                profile_data['profile_photo'] = f"/uploads/clients/{filename}"

        # Update user profile using the database function
        success = update_user_profile(user_id, profile_data)
        
        if not success:
            return jsonify({'error': 'Failed to update profile'}), 500
        
        # Update session name if first or last name changed
        first_name = profile_data.get('first_name', '')
        last_name = profile_data.get('last_name', '')
        if first_name or last_name:
            new_name = f"{first_name} {last_name}".strip()
            if new_name:
                session['name'] = new_name
        
        response_data = {'success': True, 'message': 'Profile updated successfully'}
        if first_name or last_name:
            response_data['user_name'] = session.get('name', 'User')
        
        return jsonify(response_data), 200

    except Exception as e:
        logger.error(f"Error in update_user_profile: {str(e)}")
        return jsonify({'error': 'Failed to update profile'}), 500


if __name__ == '__main__':
    create_tables()  # Ensure database tables are created
    update_users_table_for_profile()  # Update users table with profile columns
    app.run(debug=True)
