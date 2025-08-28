-- tables.sql
-- Full schema for all tables used in the Unbound3D Platform
-- Updated: August 23, 2025
-- Changes: Added Google Cloud Storage support to project_files table
-- Features: Cloud storage fields, local storage fallback, comprehensive indexing

-- USERS TABLE
CREATE TABLE IF NOT EXISTS users (
    user_id VARCHAR(20) PRIMARY KEY,
    name VARCHAR(255) NOT NULL,
    first_name VARCHAR(100),
    last_name VARCHAR(100),
    designation VARCHAR(255),
    company VARCHAR(100),
    job_title VARCHAR(100),
    location VARCHAR(255),
    address TEXT,
    city VARCHAR(100),
    state VARCHAR(100),
    zip_code VARCHAR(20),
    country VARCHAR(100),
    purpose ENUM('personal', 'industry', 'functional', 'ideal') NOT NULL,
    mobile VARCHAR(20),
    phone VARCHAR(20),
    email VARCHAR(255) NOT NULL,
    password VARCHAR(255) NOT NULL,
    is_verified BOOLEAN DEFAULT FALSE,
    ub_coins INT DEFAULT 5,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE INDEX idx_email (email),
    INDEX idx_purpose (purpose)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ID COUNTERS TABLE
CREATE TABLE IF NOT EXISTS id_counters (
    counter_type ENUM('client', 'project', 'quote', 'order') NOT NULL,
    year CHAR(4) NOT NULL,
    user_id VARCHAR(20),
    counter INT DEFAULT 0,
    PRIMARY KEY (counter_type, year, user_id(20)),
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
    INDEX idx_user_id (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- OTP CODES TABLE
CREATE TABLE IF NOT EXISTS otp_codes (
    otp_id INT AUTO_INCREMENT PRIMARY KEY,
    email VARCHAR(255) NOT NULL,
    otp_code VARCHAR(6) NOT NULL,
    expires_at TIMESTAMP NOT NULL,
    is_used BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_email_otp (email, otp_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- PROJECTS TABLE
CREATE TABLE IF NOT EXISTS projects (
    project_id VARCHAR(30) PRIMARY KEY,
    user_id VARCHAR(20) NOT NULL,
    project_name VARCHAR(255) NOT NULL,
    file_count INT DEFAULT 0,
    description TEXT,
    purpose ENUM('personal', 'industry', 'functional', 'ideal') NOT NULL,
    consultation BOOLEAN DEFAULT FALSE,
    amount DECIMAL(10,2) DEFAULT 0.0,
    status ENUM('uploaded','quoted','approved','printing','completed','delivered','paid') DEFAULT 'uploaded',
    is_deleted BOOLEAN DEFAULT FALSE,
    deleted_at TIMESTAMP NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
    INDEX idx_user_id_status (user_id, status),
    INDEX idx_project_name (project_name),
    INDEX idx_is_deleted (is_deleted),
    INDEX idx_deleted_at (deleted_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- PROJECT FILES TABLE (Updated with Cloud Storage Support)
CREATE TABLE IF NOT EXISTS project_files (
    id INT AUTO_INCREMENT PRIMARY KEY,
    file_id VARCHAR(30) NOT NULL,
    project_id VARCHAR(30) NOT NULL,
    filename VARCHAR(255) NOT NULL,
    file_path VARCHAR(255) NOT NULL,
    gcs_key VARCHAR(512) DEFAULT NULL,
    file_size BIGINT NOT NULL,
    file_type VARCHAR(50) NOT NULL,
    is_configured BOOLEAN DEFAULT FALSE,
    print_type ENUM('FDM', 'SLA', 'SLS'),
    material VARCHAR(100),
    color VARCHAR(50),
    infill_percentage INT DEFAULT 20 CHECK (infill_percentage BETWEEN 0 AND 100),
    post_processing JSON,
    scale FLOAT DEFAULT 1.0,
    painting BOOLEAN DEFAULT FALSE,
    electroplating BOOLEAN DEFAULT FALSE,
    dimensions JSON,
    volume DECIMAL(10,3),
    quality VARCHAR(50) DEFAULT NULL,
    file_description TEXT DEFAULT NULL,
    -- Cloud Storage Fields
    cloud_file_path VARCHAR(500) DEFAULT NULL,
    cloud_provider VARCHAR(20) DEFAULT 'gcp',
    cloud_url TEXT DEFAULT NULL,
    is_cloud_stored BOOLEAN DEFAULT FALSE,
    cloud_metadata JSON DEFAULT NULL,
    -- Timestamps
    uploaded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE,
    INDEX idx_project_id (project_id),
    INDEX idx_filename (filename),
    INDEX gcs_key_idx (gcs_key),
    INDEX idx_cloud_stored (is_cloud_stored),
    INDEX idx_cloud_provider (cloud_provider)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- QUOTES TABLE
CREATE TABLE IF NOT EXISTS quotes (
    quote_id VARCHAR(30) PRIMARY KEY,
    project_id VARCHAR(30) NOT NULL,
    user_id VARCHAR(20) NOT NULL,
    purpose ENUM('functional', 'ideal') NOT NULL,
    no_of_files INT NOT NULL,
    consultation BOOLEAN DEFAULT FALSE,
    description TEXT,
    total_price DECIMAL(10,2) NOT NULL,
    breakdown JSON,
    notes TEXT,
    valid_until DATE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
    INDEX idx_user_id (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ORDERS TABLE
CREATE TABLE IF NOT EXISTS orders (
    order_id VARCHAR(30) PRIMARY KEY,
    project_id VARCHAR(30),
    user_id VARCHAR(20) NOT NULL,
    order_number VARCHAR(50) NOT NULL,
    order_type ENUM('project', 'product') DEFAULT 'project',
    total_amount DECIMAL(10,2) NOT NULL,
    payment_status ENUM('pending', 'completed', 'failed') DEFAULT 'pending',
    order_status ENUM('pending', 'approved', 'printing', 'completed', 'shipped', 'delivered') DEFAULT 'pending',
    assigned_farm_id INT,
    printer_id INT,
    invoice_number VARCHAR(50),
    shipping_address TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
    FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE SET NULL,
    UNIQUE INDEX idx_order_number (order_number),
    INDEX idx_user_id_status (user_id, order_status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- PRODUCTS TABLE
CREATE TABLE IF NOT EXISTS products (
    product_id INT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(255) NOT NULL,
    category ENUM('printer', 'filament', 'accessory') NOT NULL,
    description TEXT,
    price DECIMAL(10,2) NOT NULL,
    stock_quantity INT DEFAULT 0,
    specifications JSON,
    images JSON,
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_category (category),
    INDEX idx_name (name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- CART TABLE
CREATE TABLE IF NOT EXISTS cart (
    cart_id INT AUTO_INCREMENT PRIMARY KEY,
    user_id VARCHAR(20) NOT NULL,
    product_id INT NOT NULL,
    quantity INT DEFAULT 1 CHECK (quantity > 0),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
    FOREIGN KEY (product_id) REFERENCES products(product_id) ON DELETE CASCADE,
    INDEX idx_user_id (user_id),
    UNIQUE INDEX idx_user_product (user_id, product_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- PRINT FARMS TABLE
CREATE TABLE IF NOT EXISTS print_farms (
    farm_id INT AUTO_INCREMENT PRIMARY KEY,
    owner_id VARCHAR(20) NOT NULL,
    farm_name VARCHAR(255) NOT NULL,
    location VARCHAR(255) NOT NULL,
    description TEXT,
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (owner_id) REFERENCES users(user_id) ON DELETE CASCADE,
    INDEX idx_owner_id (owner_id),
    INDEX idx_farm_name (farm_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- PRINTERS TABLE
CREATE TABLE IF NOT EXISTS printers (
    printer_id INT AUTO_INCREMENT PRIMARY KEY,
    farm_id INT NOT NULL,
    printer_name VARCHAR(255) NOT NULL,
    printer_model VARCHAR(255) NOT NULL,
    print_technology ENUM('FDM', 'SLA', 'SLS') NOT NULL,
    build_volume VARCHAR(100),
    supported_materials JSON,
    status ENUM('idle', 'printing', 'maintenance', 'offline') DEFAULT 'idle',
    current_job_id INT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (farm_id) REFERENCES print_farms(farm_id) ON DELETE CASCADE,
    INDEX idx_farm_id (farm_id),
    INDEX idx_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- PRINT JOBS TABLE
CREATE TABLE IF NOT EXISTS print_jobs (
    job_id INT AUTO_INCREMENT PRIMARY KEY,
    order_id VARCHAR(30) NOT NULL,
    printer_id INT NOT NULL,
    job_status ENUM('queued', 'printing', 'paused', 'completed', 'failed') DEFAULT 'queued',
    progress_percentage INT DEFAULT 0 CHECK (progress_percentage BETWEEN 0 AND 100),
    current_layer INT DEFAULT 0,
    total_layers INT DEFAULT 0,
    estimated_time_remaining INT,
    temperature_data JSON,
    started_at TIMESTAMP NULL,
    completed_at TIMESTAMP NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (order_id) REFERENCES orders(order_id) ON DELETE CASCADE,
    FOREIGN KEY (printer_id) REFERENCES printers(printer_id) ON DELETE CASCADE,
    INDEX idx_order_id (order_id),
    INDEX idx_printer_id_status (printer_id, job_status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- PAYMENTS TABLE
CREATE TABLE IF NOT EXISTS payments (
    payment_id VARCHAR(50) PRIMARY KEY,
    order_id VARCHAR(50) NOT NULL,
    project_id VARCHAR(30) NOT NULL,
    amount DECIMAL(10,2) NOT NULL,
    status VARCHAR(20) NOT NULL,
    razorpay_payment_id VARCHAR(50),
    razorpay_order_id VARCHAR(50),
    razorpay_signature VARCHAR(255),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE,
    INDEX idx_project_id (project_id),
    INDEX idx_order_id (order_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- CONTACT MESSAGES TABLE
CREATE TABLE IF NOT EXISTS contact_messages (
    message_id INT AUTO_INCREMENT PRIMARY KEY,
    first_name VARCHAR(255) NOT NULL,
    last_name VARCHAR(255) NOT NULL,
    email VARCHAR(255) NOT NULL,
    contact_number VARCHAR(20),
    message TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_email (email)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- END OF SCHEMA
