-- Schema Verification Queries
-- Run these to verify your database schema matches the updated tables.sql

-- Check project_files table structure
DESCRIBE project_files;

-- Verify all indexes exist
SHOW INDEX FROM project_files;

-- Check if cloud storage fields exist
SELECT COLUMN_NAME, DATA_TYPE, IS_NULLABLE, COLUMN_DEFAULT 
FROM INFORMATION_SCHEMA.COLUMNS 
WHERE TABLE_SCHEMA = 'ub' 
  AND TABLE_NAME = 'project_files' 
  AND COLUMN_NAME IN ('gcs_key', 'cloud_file_path', 'cloud_provider', 'cloud_url', 'is_cloud_stored', 'cloud_metadata')
ORDER BY COLUMN_NAME;

-- Check projects table has soft delete columns
SELECT COLUMN_NAME, DATA_TYPE, IS_NULLABLE, COLUMN_DEFAULT 
FROM INFORMATION_SCHEMA.COLUMNS 
WHERE TABLE_SCHEMA = 'ub' 
  AND TABLE_NAME = 'projects' 
  AND COLUMN_NAME IN ('is_deleted', 'deleted_at')
ORDER BY COLUMN_NAME;

-- Count files by storage type
SELECT 
    is_cloud_stored,
    COUNT(*) as file_count,
    ROUND(AVG(file_size/1024/1024), 2) as avg_size_mb
FROM project_files 
GROUP BY is_cloud_stored;
