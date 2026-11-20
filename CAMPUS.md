# Classroom | University Attendance

Classroom extends [Intelligent Face Recognition Attendance System](https://github.com/turhancan97/Intelligent-Face-Recognition-Attendance-System), upstream commit `78993c2e99f2d054198806b41f27381e7d3cc7e7`. The original MIT license and source attribution are included. Teachers can record attendance manually or enable the optional FaceNet camera check-in station.

## Start locally

From the project root with Python 3.12:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-campus.txt
export ATTENDANCE_SECRET="$(python -c 'import secrets; print(secrets.token_hex(32))')"
export ATTENDANCE_HTTPS=0
flask --app campus create-user demo@example.test
flask --app campus seed-demo demo@example.test --size 170
flask --app campus run
```

Open `http://127.0.0.1:5000` and use the password you entered. For a demonstration, open **Sessions**, schedule a session for **Demo cohort**, and start attendance. Use roster search and **Select visible** to review sets of students. Complete collection, finalize all reviewed records, then open **Reports** for PDF, Excel, and CSV. Seeding is optional and should be done in a separate demo database.

The frontend and Flask API run together on the same URL. `ATTENDANCE_SECRET` is required and must have at least 32 characters. `ATTENDANCE_HTTPS=1` is the default and requires HTTPS for cookies. `ATTENDANCE_DB` optionally overrides the initialized SQLite path under Flask's instance directory. Use a stable secret across restarts. Preserve the SQLite file in backups.

## Upstream audit and architecture

The legacy Flask app serves Jinja forms and connects to Firebase Realtime Database and Cloud Storage during import. OpenCV Haar cascades locate faces, dlib aligns facial landmarks, and DeepFace `Facenet` creates embeddings. Matching uses nearest cosine distance and a fixed threshold. The route returns after its first matching attempt, keys identities by name, and tracks per-class counters in `Students` without timestamps, sessions, or audit events. The classroom scale and false-match rate were never established in this work.

The audit also found a hard-coded Flask signing key, shared mutable camera/upload state, a hard-coded dlib model path, credential-dependent initialization, and student passwords stored as submitted. The upstream detection source is retained for reference. The Classroom entry point loads only the new Flask package and serves only its own assets. The root package no longer imports the legacy detector eagerly.

The new Flask package serves a responsive HTML, CSS, and JavaScript frontend and JSON APIs. A single origin supports signed cookies and CSRF checks. SQLite adds owner-scoped rosters, classes, enrollments, sessions, attendance, and append-only audit entries at the API layer. Starting a session snapshots the active enrollment as pending. Transactions serialize state transitions and corrections. A composite key prevents duplicate student/session records. Reports include finalized records, and corrections are reflected on subsequent exports. Analytics count present and late entries in the numerator and exclude excused and pending records from the denominator.

### Firebase roster migration

Export the upstream Firebase Realtime Database `Students` node as a root-shaped JSON object `{"Students": {...}}`. Use an empty account or confirm the incoming student IDs are unique under the target teacher:

```bash
flask --app campus import-legacy-roster demo@example.test /path/to/export.json --module "Engineering"
```

The importer maps IDs, names, emails, and class memberships. Passwords, images, and embeddings are ignored. Numeric attendance counters have no date or session identity to migrate. Imports are atomic. Live Firebase connectivity was not exercised.

## API contract

All routes use the `/api` prefix. The initial page embeds a CSRF token. Mutations require it in `X-CSRF-Token`. Reload after login to obtain the rotated token. Authentication uses the signed Flask session cookie. The API returns a JSON `error` for invalid inputs (400), missing sessions (401), invalid CSRF tokens (403), resources outside the teacher's workspace (404), duplicate records or invalid state transitions (409), and login throttling (429).

| Method and path | Request and result |
| --- | --- |
| POST /login, POST /logout | Login accepts email and password. Both return ok. |
| PATCH /profile | Name plus optional current_password and password. Returns ok. |
| GET, POST /students | GET accepts q, class_id, page. Returns items, total, page. POST accepts id_code, name, optional email or a students array. Returns created count. |
| GET, PATCH /students/:id | GET returns student and history. PATCH accepts id_code, name, optional email and active. Returns ok. |
| GET, POST /classes | Lists classes or creates one from name and module. Returns items or id. |
| GET, PATCH /classes/:id | GET returns class_data and students. PATCH accepts name and module. Returns ok. |
| POST /classes/:id/enrollment | Accepts ids and optional remove boolean. Returns ok. |
| GET, POST /sessions | Lists up to 250 sessions or creates one using class_id, day (ISO date), start and end (local time). Returns items or id. |
| GET, PATCH /sessions/:id | GET returns session, records, and recent audit entries. PATCH accepts state. Returns ok. |
| PATCH /sessions/:id/records | Accepts student ids, status, and reason for finalized corrections. Returns ok. Repeating the same status does not duplicate events. |
| GET /analytics | Accepts from, to, and optional today. Returns grouped results and dashboard counts. |
| GET /reports/:kind | kind is csv, xlsx, or pdf. Accepts from, to, class_id, session_id, or student_id. Returns a file. |

## Verification

```bash
python -m unittest discover -s tests -v
node --check campus/static/campus.js
```

The backend suite covers authentication, CSRF, tenant isolation, student editing, duplicate prevention, enrollment, state transitions, corrections, and all three report formats. It tests synthetic cohorts of 50, 170, and 300. These are local test-client measurements, not end-user latency benchmarks.

Optional browser suite, using a disposable database seeded for demo@example.test with 170 students. Start Flask on port 5071 or set ATTENDANCE_URL to your local server:

```bash
npm install --no-save playwright
npx playwright install chromium
ATTENDANCE_TEST_PASSWORD='your-test-password' node tests/browser.cjs
```

## Deployment

Copy `.env.example` to `.env`, set a generated secret, and keep HTTPS enabled behind your TLS reverse proxy. Run `docker compose up --build -d`. The container binds to a loopback host port and persists records in a named volume. Create accounts with `docker compose exec attendance flask --app campus create-user teacher@example.test`. Build and deployment instructions are provided. Docker execution was not verified in the development environment.

Before institutional use, review access, backups, retention, password recovery, and incident response with the university. The camera feature is opt-in and stores face templates in the local attendance database. Evaluate Law 09-08 and applicable CNDP formalities with the institution before introducing biometric processing. [CNDP guidance on biometric data](https://www.cndp.ma/wp-content/uploads/2025/06/fiche_CNDP_BIO_PC_fr.pdf).

## Remaining work

Validate the model, thresholds, throughput, and photo-spoofing risk with the university before using camera check-in for official records. Use the manual workflow for students who decline enrollment. The current user model provides isolated teacher workspaces. Shared classes, administrator management, self-service password reset, and translated UI are pending. The local theme preference is stored per browser. SQLite targets a single application host. Benchmark institutional concurrency before using it for live classes.

The distributed archive includes the upstream source, attribution, and non-image documentation. It omits upstream sample portraits, screenshot assets, and the legacy Firebase configuration. The Classroom application and tests do not use those files.

## Laptop camera check-in

On your Mac, use the same Python 3.12 virtual environment as the app. Stop Flask with Ctrl+C, then run:

```bash
python -m pip install -r requirements-vision.txt
export ATTENDANCE_CAMERA=1
flask --app campus run
```

Use localhost and allow the site to access your camera. FaceNet downloads its pretrained weights on first use. In **Students**, open a consenting student's profile, tick the consent checkbox and use **Upload and enroll** with up to three clear JPEG or PNG photos of that student alone, ideally one facing forward and one each turned slightly left and right. You can also start the camera and select **Capture and enroll**. Both options save face templates against the open student profile. A new enrollment replaces the previous set. Existing single-photo enrollments still work. Uploaded photos are resized in the browser and processed in memory. In an active attendance session, select **Start camera** under **Camera check-in** and let enrolled students face the laptop one at a time. A match across two frames marks the student **Present** and updates the roster and pending count. The teacher can still review or correct the records.

Camera check-in compares FaceNet embeddings with those of consenting students on the session roster, using OpenCV face detection and cosine distance. It leaves uncertain and missing matches pending. The two-frame check does not establish liveness, and this is intended for a teacher-supervised station. Browser frames are processed in memory. Protect the SQLite file and any backups, which contain the face templates. Templates can be removed from student profiles. Use manual check-in for anyone who declines or cannot be matched. The optional vision packages are for the local setup above. The documented Docker image contains the manual workflow.

## Google sign-in

To enable **Continue with Google**, create a Google OAuth client of type **Web application** and register the exact redirect URI `http://127.0.0.1:5001/auth/google/callback` for the local demo. For another deployment, set `GOOGLE_REDIRECT_URI` and register that same URL with Google. [Google OAuth setup](https://developers.google.com/identity/protocols/oauth2/web-server).

Set `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` in the server environment and restart Flask. Keep the secret outside source control. An administrator must provision a Classroom account with the same verified Gmail or Google Workspace address before the user can sign in. On first successful sign-in, Classroom links that account to the Google subject identifier.

### Local OAuth configuration

Install the updated campus requirements, copy `.env.example` to `.env` if you do not already have one, then fill in the credentials for each provider you want enabled. Flask loads this local file automatically. Environment variables already exported in your shell take precedence. The local `.env` file is ignored by Git.

| Provider | App registration | Local Web redirect URI |
| --- | --- | --- |
| Google | Google Cloud OAuth client of type Web application | `http://127.0.0.1:5001/auth/google/callback` |
| Outlook | Microsoft Entra app registration with personal Microsoft accounts enabled | `http://127.0.0.1:5001/auth/microsoft/callback` |

Microsoft Entra requires an application manifest entry for an HTTP redirect using the literal `127.0.0.1`. Alternatively, register `http://localhost:5001/auth/microsoft/callback` as a Web redirect and set `MICROSOFT_REDIRECT_URI` to the same URL. Start and finish sign-in on the same hostname so the browser can send the session cookie. If you use `localhost` for both providers, register the Google callback with `localhost` as well and set `GOOGLE_REDIRECT_URI` accordingly. [Microsoft redirect URI guidance](https://learn.microsoft.com/en-us/entra/identity-platform/reply-url).

Use the Microsoft client secret **Value** as `MICROSOFT_CLIENT_SECRET`. Leave `MICROSOFT_TENANT_ID` blank for personal accounts, or use your university tenant UUID for an app restricted to that tenant. Sign in with your existing Classroom account first and use **Settings → Connected sign-in → Connect Microsoft**. Future Outlook sign-ins use the linked Microsoft identity.
