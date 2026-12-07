# SmartAttend

**Smart Attendance Monitoring & Academic Performance Prediction System**

An educational analytics and computer vision prototype that combines face-recognition attendance, academic records, machine-learning performance prediction and early risk identification in a role-based faculty dashboard.

## Features

- Browser-based face registration and live attendance using ArcFace embeddings.
- Student and syllabus management, automatic student IDs and class-wise roll numbers.
- Teacher-to-course and class mapping through validated CSV imports.
- Subject-wise attendance, flexible exam marks entry and academic analytics.
- Predicted performance scores and Low / Medium / High risk indicators.
- Dashboard, filtered reports and CSV / PNG / PDF exports.
- Background training and prediction jobs, model versioning and drift monitoring.
- Role-based access, login throttling, CSRF protection and audit logging.

## User roles

| Role | Responsibilities |
| --- | --- |
| Admin | Institution-wide records, user management, audit logs, model administration and deletions. |
| HOD | Institution-wide academic views, student and syllabus management, teacher mapping and prediction workflows. |
| Teacher | Assigned courses and classes, attendance, marks, student views, reports and predictions within the assigned scope. |

## Technology stack

| Layer | Technology |
| --- | --- |
| Frontend | HTML, CSS, JavaScript, Jinja templates, Bootstrap, Chart.js |
| Backend | Python, Flask, Waitress |
| Database | MySQL, PyMySQL, versioned SQL migrations |
| Computer vision | OpenCV, InsightFace ArcFace (buffalo_l), ONNX Runtime |
| Vector search | NumPy; optional FAISS |
| Data analytics | Pandas, NumPy, Matplotlib |
| Machine learning | Scikit-learn, Joblib |
| Testing | Pytest |
| Hosting | Waitress, optional Nginx and HTTPS |

## System architecture

```mermaid
flowchart TD
    U[Admin / HOD / Teacher] --> B[Browser dashboard and camera]
    B --> F[Flask routes and access controls]
    F --> S[Academic and attendance services]
    F --> V[Face registration and recognition]
    F --> J[Background ML jobs]
    S --> D[(MySQL)]
    V --> G[Local face embeddings and vector gallery]
    V --> S
    J --> D
    J --> M[Versioned ML model registry]
    D --> A[Analytics and reports]
    A --> B
```

### Face recognition workflow

1. Register a student and capture face samples using the browser camera.
2. Send JPEG frames to the Flask backend for processing.
3. Extract normalized 512-dimensional ArcFace embeddings and build the face gallery.
4. Compare live embeddings using cosine similarity, with tracking and periodic identity checks.
5. Record attendance for the selected subject and class within the user's authorized scope.

The default configuration targets 15 samples per student and uses a cosine similarity threshold of 0.45. The first use may download the ArcFace model pack. Browser camera access requires HTTPS or localhost.

### Academic prediction workflow

1. Collect attendance percentage, average marks percentage and previous GPA.
2. Clean the synthetic training dataset and prepare features.
3. Compare Linear Regression, Decision Tree and Random Forest regressors using cross-validation.
4. Tune the selected model where applicable and report MAE and R².
5. Save model versions, predict student performance and derive risk categories.
6. Display predictions, missing-data indicators and analytics in the dashboard.

**Data limitation:** Training uses synthetic academic outcomes, not verified real final-exam labels. Current student records can be used for inference, but real-world predictive validity has not been established. The current training code compares candidates before the final train/test split; reported evaluation should not be treated as an independent external validation.

## Getting started (Windows PowerShell)

### Prerequisites

- Python 3.11 (the version configured in CI)
- A running MySQL server and an account with permission to create or migrate the application database
- Git and a browser with camera permissions
- Internet access for the initial model download and CDN assets

### 1. Clone and install

```powershell
git clone https://github.com/INIYAA12/SmartAttend.git
cd SmartAttend
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

### 2. Configure MySQL

Create a local file named `.env` in the project root (it is ignored by Git). Replace the example credentials with your own MySQL account details.

```dotenv
APP_ENV=development
HOST=127.0.0.1
PORT=5000
MYSQL_HOST=127.0.0.1
MYSQL_PORT=3306
MYSQL_USER=your_mysql_user
MYSQL_PASSWORD=your_mysql_password
MYSQL_DATABASE=smartattend
AUTO_SEED_DEMO=1
```

The application applies numbered MySQL migrations at startup. Use a fresh database for the demo. See [MySQL setup](MYSQL_SETUP.md) for the additional SQL import option; avoid importing or resetting an existing database without a backup.

### 3. Run

```powershell
python app.py
```

Open **http://127.0.0.1:5000**. With demo seeding enabled, a fresh database is populated with synthetic school records and an initial prediction model.

For a production-style local server:

```powershell
python serve.py
```

### Demo accounts (local evaluation only)

| Username | Demo password | Role |
| --- | --- | --- |
| admin | admin123 | Admin |
| hod | hod12345 | HOD |
| teacher_a / teacher_b / teacher_c | teacher123 | Teacher |

Change or remove demo accounts before any public deployment. For a fresh non-demo installation set `AUTO_SEED_DEMO=0` and supply a strong `INITIAL_ADMIN_PASSWORD`.

## CSV imports

| Import | Expected columns |
| --- | --- |
| Students | name, department, year, section, semester, email, cgpa |
| Syllabus | subject_code, subject_name |
| Teacher mapping | teacher_name, teacher_email, subject_code, department, year, section |

Teacher mapping creates accounts for new teachers with temporary passwords and supports updating assignments. Import results identify rejected rows. Treat exported temporary passwords as sensitive.

## Demo data

The built-in synthetic school contains 45 students across three sections, eight subjects, approximately five weeks of attendance and multiple exams per subject. Three new admissions demonstrate missing-history handling. Face embeddings are not pre-seeded; register consenting test participants to demonstrate recognition.

## Repository structure

```text
SmartAttend/
├── app.py                 # Flask application and startup
├── serve.py               # Waitress entry point
├── config.py              # Environment and application settings
├── academic/              # Marks and academic feature computation
├── analytics/             # Charts and reporting helpers
├── core/                  # Security, bootstrap, jobs and logging
├── database/              # MySQL access, migrations and demo seeding
├── face_reco/             # Browser sessions, embedding, tracking and recognition
├── ml/                    # Preprocessing, training, prediction, registry and drift
├── routes/                # Flask endpoints and role-specific pages
├── services/              # Access control, validation and business logic
├── templates/             # Jinja HTML pages
├── static/                # Styles
├── data/                  # Local data and face embeddings
├── models/                # Local model registry and face gallery
├── tests/                 # Automated tests
├── tools/                 # Camera diagnostics and password reset
├── docs/                  # Architecture reference
├── deploy/                # Reverse proxy configuration
├── .github/workflows/     # CI workflow
├── .vscode/               # Editor settings
├── smartattend_mysql.sql  # SQL setup/import option
├── MYSQL_SETUP.md         # Database guide
├── HOSTING.md             # VPS deployment guide
└── requirements*.txt      # Runtime, development and optional dependencies
```

Legacy SQLite migrations are retained for reference only; MySQL is the current database.

## Testing

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest tests/test_roles.py -q
python -m pytest tests/test_browser_camera.py -q
python -m pytest tests -q
```

Use a disposable MySQL environment with test database creation/deletion permissions, never a production database. Tests cover authentication, role scoping, browser camera flows, attendance, marks, prediction, charts, security and vision. The real-model test may skip when weights cannot be downloaded.

**Verification status:** The repository contains tests, but the current full-suite pass count has not been reverified after the MySQL migration. Some legacy tests may require migration updates. The existing CI workflow does not provision MySQL.

## Deployment and configuration

Follow [HOSTING.md](HOSTING.md) for VPS + MySQL + Nginx + HTTPS setup. Run one server process because browser sessions and background jobs are held in process memory. The existing Docker Compose file is a legacy SQLite configuration and is not a ready-to-use MySQL deployment.

Key environment settings include `MYSQL_*`, `SECRET_KEY`, `APP_ENV`, `AUTO_SEED_DEMO`, `INITIAL_ADMIN_PASSWORD`, `SESSION_COOKIE_SECURE`, `JOB_WORKERS`, `VECTOR_BACKEND` and `LOG_LEVEL`. The application exposes a health endpoint at `/health`.

## Security, privacy and limitations

- Face embeddings are sensitive biometric data even though face images are not retained by the registration storage design. Obtain consent and institutional authorization; restrict access, define retention/deletion policies and protect backups.
- Keep credentials, real student records, embeddings, generated models and database backups out of Git. Review SQL exports before sharing.
- Use HTTPS, strong secrets, non-demo accounts and a restricted database account for deployment.
- No liveness/anti-spoofing protection is implemented; a photograph may fool recognition.
- Recognition depends on lighting, camera quality and matching conditions.
- Academic risk predictions are advisory, not validated decisions about students.
- Multi-process scaling and production load capacity have not been verified.

## Additional documentation

- [MySQL setup](MYSQL_SETUP.md)
- [Hosting guide](HOSTING.md)
- [Architecture reference](docs/ARCHITECTURE.md)
- [Project summary](PROJECT_SUMMARY.md)

The architecture reference and project summary contain older SQLite and server-camera descriptions. This README reflects the current MySQL and browser-camera implementation.

## Maintainer

[Iniyaa M — GitHub](https://github.com/INIYAA12)
