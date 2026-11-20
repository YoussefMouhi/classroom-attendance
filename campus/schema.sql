CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,email TEXT UNIQUE NOT NULL,name TEXT NOT NULL,password TEXT NOT NULL,role TEXT NOT NULL CHECK(role IN ('teacher','admin')));
CREATE TABLE IF NOT EXISTS students(id INTEGER PRIMARY KEY,owner INTEGER NOT NULL REFERENCES users,id_code TEXT NOT NULL,name TEXT NOT NULL,email TEXT NOT NULL DEFAULT '',active INTEGER NOT NULL DEFAULT 1,UNIQUE(owner,id_code));
CREATE TABLE IF NOT EXISTS classes(id INTEGER PRIMARY KEY,owner INTEGER NOT NULL REFERENCES users,name TEXT NOT NULL,module TEXT NOT NULL,UNIQUE(owner,name,module));
CREATE TABLE IF NOT EXISTS enrollments(class_id INTEGER REFERENCES classes,student_id INTEGER REFERENCES students,PRIMARY KEY(class_id,student_id));
CREATE TABLE IF NOT EXISTS sessions(id INTEGER PRIMARY KEY,class_id INTEGER NOT NULL REFERENCES classes,day TEXT NOT NULL,start TEXT NOT NULL,end TEXT NOT NULL,state TEXT NOT NULL DEFAULT 'draft');
CREATE TABLE IF NOT EXISTS records(session_id INTEGER REFERENCES sessions,student_id INTEGER REFERENCES students,status TEXT NOT NULL DEFAULT 'Pending review' CHECK(status IN ('Pending review','Present','Absent','Late','Excused')),updated TEXT,reviewer INTEGER REFERENCES users,PRIMARY KEY(session_id,student_id));
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,session_id INTEGER REFERENCES sessions,student_id INTEGER REFERENCES students,actor INTEGER NOT NULL REFERENCES users,before TEXT,after TEXT NOT NULL,reason TEXT NOT NULL,at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS sessions_class_day ON sessions(class_id,day);
CREATE INDEX IF NOT EXISTS records_student ON records(student_id);
CREATE TABLE IF NOT EXISTS face_templates(student_id INTEGER PRIMARY KEY REFERENCES students,
    vector TEXT NOT NULL, consent_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS camera_records(session_id INTEGER, student_id INTEGER,
    PRIMARY KEY(session_id,student_id), FOREIGN KEY(session_id,student_id) REFERENCES records(session_id,student_id));

CREATE TABLE IF NOT EXISTS archived_classes (
    class_id INTEGER PRIMARY KEY REFERENCES classes(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS google_accounts (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    subject TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS microsoft_accounts (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    issuer TEXT NOT NULL,
    subject TEXT NOT NULL,
    UNIQUE(issuer, subject)
);
