-- Role-based access: admin / hod / teacher, plus the teacher -> course -> class mapping.

ALTER TABLE users MODIFY role ENUM('admin','hod','teacher') NOT NULL;

ALTER TABLE users
    ADD COLUMN full_name VARCHAR(120) NULL,
    ADD COLUMN email VARCHAR(120) NULL,
    ADD COLUMN must_change_password TINYINT(1) NOT NULL DEFAULT 0;

ALTER TABLE users ADD UNIQUE KEY uq_users_email (email);

-- One row = "this teacher teaches this subject to this class (department + year + section)".
CREATE TABLE IF NOT EXISTS teacher_assignments (
    id         INT AUTO_INCREMENT PRIMARY KEY,
    user_id    INT NOT NULL,
    subject_id INT NOT NULL,
    department VARCHAR(80) NOT NULL,
    year       VARCHAR(16) NOT NULL,
    section    VARCHAR(16) NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_assignment (user_id, subject_id, department, year, section),
    INDEX idx_assign_class (department, year, section),
    CONSTRAINT fk_assign_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    CONSTRAINT fk_assign_subject FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

ALTER TABLE students ADD INDEX idx_students_class (department, year, section);
ALTER TABLE students ADD INDEX idx_students_email (email);
