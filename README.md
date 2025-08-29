Application Deployment Guide

This guide outlines the commands to manage and run the `UBR3` application on a Debian GNU/Linux system using `gunicorn`. Follow these steps to kill existing processes, verify setup, and start the application.

## Prerequisites
- Ensure you’re in the `~/UBR3/UBR3` directory where the application files (`app.py`, `requirements.txt`, etc.) are located.
- The application likely uses a database (e.g., MySQL, as indicated by `mysql-apt-config_0.8.29-1_all.deb`).
- Python 3 and `pip` are installed.

## Steps

### 1. Check for Running Gunicorn Processes
Identify any `gunicorn` processes running the `UBR3` application:
```bash
ps aux | grep gunicorn
```
- Look for processes like `/usr/bin/python3 /home/tech/.local/bin/gunicorn --workers 1 --bind 127.0.0.1:5000 app:app`.
- Note the PIDs (e.g., 666835, 668395).

### 2. Kill Existing Gunicorn Processes
If `gunicorn` processes are running, terminate them to free port 5000:
```bash
sudo kill -9 <PID1> <PID2>
```
- Replace `<PID1> <PID2>` with actual PIDs (e.g., `sudo kill -9 666835 668395`).
- Verify processes are terminated:
  ```bash
  ps aux | grep gunicorn
  ```
  Only the `grep gunicorn` command should appear.

### 3. Verify Port 5000 is Free
Ensure no process is binding port 5000:
```bash
sudo netstat -tulnp | grep :5000
```
- No output indicates the port is free. If output appears, note the PID and kill it.

### 4. Install Dependencies
Install required Python packages from `requirements.txt`:
```bash
pip install -r requirements.txt
```
- If using a virtual environment, activate it first:
  ```bash
  source venv/bin/activate
  ```

### 5. Start the Gunicorn Server
Run the `UBR3` application with `gunicorn`:
```bash
nohup gunicorn --workers 1 --bind 127.0.0.1:5000 app:app > gunicorn.log 2>&1 &
```
- This runs `gunicorn` with 1 worker, binding to `127.0.0.1:5000`, and logs output to `gunicorn.log`.
- Note the PID of the new process (e.g., 879811).

### 6. Verify Gunicorn is Running
Check for the `gunicorn` process:
```bash
ps aux | grep gunicorn
```
Confirm port 5000 is in use:
```bash
sudo netstat -tulnp | grep :5000
```
- Expect output like: `tcp 0 0 127.0.0.1:5000 0.0.0.0:* LISTEN <PID>/python3`.

### 7. Test the Application
Test the application locally:
```bash
curl http://127.0.0.1:5000
```
- A response (e.g., HTML, JSON) indicates the app is running.
- If it fails, check the log file:
  ```bash
  cat gunicorn.log
  ```

### 8. Check Database (if applicable)
If the application uses a database (e.g., MySQL), ensure it’s running:
```bash
sudo systemctl status mysql
```
Start it if needed:
```bash
sudo systemctl start mysql
```
- Verify database credentials in `database.py` match your setup.

### 9. Optional: Make Application Accessible Externally
To access the application remotely, bind to `0.0.0.0:5000`:
```bash
kill -9 <gunicorn_PID>
nohup gunicorn --workers 1 --bind 0.0.0.0:5000 app:app > gunicorn.log 2>&1 &
```
- Access via `http://<server-ip>:5000`.
- For production, use a reverse proxy (e.g., Nginx) for security.

## Troubleshooting
- **No response from `curl`**: Check `gunicorn.log` for errors (e.g., missing dependencies, database issues).
- **Port conflict**: Ensure port 5000 is free (step 3).
- **Database errors**: Verify MySQL is running and `database.py` credentials are correct.
- **Permission issues**: Ensure the user has access to files and ports. Use `sudo` for ports below 1024.

## Notes
- Always check `gunicorn.log` for detailed error messages.
- If modifying `database.py` or other files, ensure changes are saved and compatible with the application.
- For production, configure a reverse proxy and secure the server.
