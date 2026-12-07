# Hosting SmartAttend online (VPS + MySQL)

The camera now runs in the **user's browser** (face registration and live attendance), so it works
on a hosted site. The one hard requirement: **the site must be served over HTTPS** -- browsers
refuse camera access on plain-HTTP pages (except `localhost`).

## 1. Server
Ubuntu 22.04/24.04 VPS, **2 GB RAM or more** (the face model is heavy), and a domain name pointing at it.

```bash
sudo apt update
sudo apt install -y python3-venv python3-pip mysql-server nginx certbot python3-certbot-nginx libgl1 libglib2.0-0
```

## 2. Database (your data)
On your PC, export what you have now:
```bash
mysqldump -u root -p smartattend > backup.sql
```
On the server:
```bash
sudo mysql -e "CREATE DATABASE smartattend CHARACTER SET utf8mb4;"
sudo mysql -e "CREATE USER 'smartattend_user'@'localhost' IDENTIFIED BY 'USE-A-STRONG-PASSWORD';"
sudo mysql -e "GRANT ALL ON smartattend.* TO 'smartattend_user'@'localhost';"
mysql -u smartattend_user -p smartattend < backup.sql
```
Keep MySQL listening on localhost only (the default).

## 3. App
```bash
cd /opt && sudo mkdir smartattend && sudo chown $USER smartattend && cd smartattend
# upload the project here (scp / git), then:
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```
Create `/opt/smartattend/.env`:
```
APP_ENV=production
HOST=127.0.0.1
PORT=5000
MYSQL_HOST=127.0.0.1
MYSQL_USER=smartattend_user
MYSQL_PASSWORD=USE-A-STRONG-PASSWORD
MYSQL_DATABASE=smartattend
SECRET_KEY=PUT-A-LONG-RANDOM-STRING-HERE
SESSION_COOKIE_SECURE=1
AUTO_SEED_DEMO=0
```
Run it once by hand to check: `python serve.py` (stop with Ctrl+C).

### Keep it running (systemd)
`/etc/systemd/system/smartattend.service`
```
[Unit]
Description=SmartAttend
After=network.target mysql.service

[Service]
WorkingDirectory=/opt/smartattend
ExecStart=/opt/smartattend/.venv/bin/python serve.py
Restart=always
User=YOUR_LINUX_USER

[Install]
WantedBy=multi-user.target
```
```bash
sudo systemctl daemon-reload && sudo systemctl enable --now smartattend
```
**Run exactly one instance** (sessions and background jobs live inside the process).

## 4. nginx + HTTPS
`/etc/nginx/sites-available/smartattend`
```
server {
    server_name yourdomain.com;
    client_max_body_size 6m;
    location / {
        proxy_pass http://127.0.0.1:5000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```
```bash
sudo ln -s /etc/nginx/sites-available/smartattend /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d yourdomain.com        # free HTTPS certificate
```

## 5. Face data must persist
Registered faces live in `data/faces/` and `models/face_gallery.npz` inside the project folder.
**Back them up with the database** and don't delete them on redeploy:
```bash
mysqldump -u smartattend_user -p smartattend > backup_$(date +%F).sql
tar czf faces_$(date +%F).tgz data/faces models/face_gallery.npz
```

## 6. Before real use
* Change/delete the demo logins (`admin123`, `hod12345`, `teacher123`).
* Student face data is biometric data: get your institution's consent/approval first.
* First camera use downloads the face model (~300 MB) once, so the first start is slow.
* Each live-attendance frame is processed on the server (CPU): a 2-core server handles a few
  teachers at once; for a big college use 4+ cores.
