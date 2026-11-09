CREATE DATABASE netmon CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE netmon;

-- 1. PENGGUNA
CREATE TABLE users (
  id                 INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  username           VARCHAR(50)  NOT NULL,
  password_hash      VARCHAR(255) NOT NULL,
  full_name          VARCHAR(100) NULL,
  role               ENUM('admin','operator','viewer') NOT NULL DEFAULT 'viewer',
  is_active          TINYINT(1)   NOT NULL DEFAULT 1,
  failed_login_count TINYINT UNSIGNED NOT NULL DEFAULT 0,
  locked_until       DATETIME     NULL,
  last_login_at      DATETIME     NULL,
  created_at         DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at         DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uq_users_username (username)
) ENGINE=InnoDB;

-- 2. PERANGKAT
CREATE TABLE devices (
  id                   INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  name                 VARCHAR(100) NOT NULL,
  ip_address           VARCHAR(45)  NOT NULL,
  device_type          VARCHAR(50)  NOT NULL,
  location             VARCHAR(100) NULL,
  description          TEXT         NULL,
  mac_address          CHAR(17)     NULL,
  check_method         ENUM('icmp','tcp', 'arp') NOT NULL DEFAULT 'icmp',
  tcp_port             SMALLINT UNSIGNED NULL,
  interval_seconds     INT UNSIGNED NULL,             -- NULL = pakai default di settings
  is_active            TINYINT(1)   NOT NULL DEFAULT 1,  -- 0 = nonaktif/maintenance
  status               ENUM('up','down','unknown') NOT NULL DEFAULT 'unknown',
  consecutive_failures TINYINT UNSIGNED NOT NULL DEFAULT 0,
  last_check_at        DATETIME(3)  NULL,
  last_connect_at      DATETIME(3)  NULL,
  last_latency_ms      DECIMAL(8,2) NULL,
  last_packet_loss     TINYINT UNSIGNED NULL,
  next_check_at        DATETIME(3)  NULL,             -- dipakai scheduler
  manual_requested_at  DATETIME(3)  NULL,
  created_at           DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at           DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uq_devices_ip (ip_address),
  KEY idx_devices_status (status),
  KEY idx_devices_type (device_type),
  KEY idx_devices_location (location),
  KEY idx_devices_name (name),
  KEY idx_devices_due (is_active, next_check_at),
  CONSTRAINT chk_dev_tcp  CHECK (check_method <> 'tcp' OR tcp_port IS NOT NULL),
  CONSTRAINT chk_dev_intv CHECK (interval_seconds IS NULL OR interval_seconds >= 60)
) ENGINE=InnoDB;

-- 3. HASIL PEMERIKSAAN
CREATE TABLE check_results (
  id              BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  device_id       INT UNSIGNED NOT NULL,
  checked_at      DATETIME(3)  NOT NULL,
  check_kind      ENUM('regular','retry', 'manual') NOT NULL DEFAULT 'regular',
  method          ENUM('icmp','tcp', 'arp') NOT NULL,
  success         TINYINT(1)   NOT NULL,
  latency_avg_ms  DECIMAL(8,2) NULL,
  latency_min_ms  DECIMAL(8,2) NULL,
  latency_max_ms  DECIMAL(8,2) NULL,
  packet_loss_pct TINYINT UNSIGNED NOT NULL,
  status_after    ENUM('up','down','unknown') NOT NULL,
  KEY idx_cr_device_time (device_id, checked_at),
  KEY idx_cr_time (checked_at),
  CONSTRAINT fk_cr_device FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE,
  CONSTRAINT chk_cr_loss  CHECK (packet_loss_pct BETWEEN 0 AND 100)
) ENGINE=InnoDB;

-- 4. INSIDEN (nama dan IP disalin agar riwayat tetap utuh jika perangkat dihapus)
CREATE TABLE incidents (
  id                 BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  device_id          INT UNSIGNED NULL,
  device_name        VARCHAR(100) NOT NULL,
  device_ip          VARCHAR(45)  NOT NULL,
  first_failure_at   DATETIME(3)  NOT NULL,
  down_confirmed_at  DATETIME(3)  NOT NULL,
  recovered_at       DATETIME(3)  NULL,
  duration_seconds   INT UNSIGNED NULL,
  note               VARCHAR(255) NULL,
  KEY idx_inc_device_time (device_id, first_failure_at),
  KEY idx_inc_open (recovered_at),
  KEY idx_inc_time (first_failure_at),
  CONSTRAINT fk_inc_device FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE SET NULL
) ENGINE=InnoDB;

-- 5. RINGKASAN HARIAN (hasil retensi)
CREATE TABLE daily_summaries (
  device_id        INT UNSIGNED NOT NULL,
  summary_date     DATE         NOT NULL,
  latency_min_ms   DECIMAL(8,2) NULL,
  latency_avg_ms   DECIMAL(8,2) NULL,
  latency_max_ms   DECIMAL(8,2) NULL,
  avg_packet_loss  DECIMAL(5,2) NOT NULL,
  total_checks     INT UNSIGNED NOT NULL,
  failed_checks    INT UNSIGNED NOT NULL,
  uptime_pct       DECIMAL(5,2) NOT NULL,
  PRIMARY KEY (device_id, summary_date),
  CONSTRAINT fk_ds_device FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- 6. HEARTBEAT ENGINE (satu baris)
CREATE TABLE engine_heartbeat (
  id          TINYINT UNSIGNED PRIMARY KEY DEFAULT 1,
  last_beat_at DATETIME(3) NOT NULL,
  hostname    VARCHAR(100) NULL,
  version     VARCHAR(30)  NULL,
  CONSTRAINT chk_hb_single CHECK (id = 1)
) ENGINE=InnoDB;

-- 7. PENGATURAN
CREATE TABLE settings (
  setting_key   VARCHAR(64)  PRIMARY KEY,
  setting_value VARCHAR(255) NOT NULL,
  updated_by    INT UNSIGNED NULL,
  updated_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB;

INSERT INTO settings (setting_key, setting_value) VALUES
 ('default_interval_seconds','300'),
 ('retry_interval_seconds','60'),
 ('down_threshold','3'),
 ('ping_count','4'),
 ('ping_timeout_ms','2000'),
 ('max_concurrency','20'),
 ('stale_multiplier','3'),
 ('heartbeat_stale_seconds','120'),
 ('detail_retention_days','90'),
 ('audit_retention_days','365'),
 ('session_hours','8');

-- 8. AUDIT LOG (tanpa FK ke users agar catatan tetap ada walau pengguna dihapus)
CREATE TABLE audit_logs (
  id          BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  created_at  DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  user_id     INT UNSIGNED NULL,
  username    VARCHAR(50)  NULL,
  action      VARCHAR(50)  NOT NULL,      -- contoh: login, device.delete, user.role_change
  object_type VARCHAR(30)  NULL,
  object_id   VARCHAR(50)  NULL,
  result      ENUM('success','failure') NOT NULL,
  client_ip   VARCHAR(45)  NULL,
  details     JSON         NULL,          -- ringkasan perubahan, tanpa password
  KEY idx_al_time (created_at),
  KEY idx_al_user_time (user_id, created_at),
  KEY idx_al_action (action, created_at)
) ENGINE=InnoDB;