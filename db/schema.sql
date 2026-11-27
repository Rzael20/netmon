
/*!40101 SET @OLD_CHARACTER_SET_CLIENT=@@CHARACTER_SET_CLIENT */;
/*!40101 SET @OLD_CHARACTER_SET_RESULTS=@@CHARACTER_SET_RESULTS */;
/*!40101 SET @OLD_COLLATION_CONNECTION=@@COLLATION_CONNECTION */;
/*!50503 SET NAMES utf8mb4 */;
/*!40103 SET @OLD_TIME_ZONE=@@TIME_ZONE */;
/*!40103 SET TIME_ZONE='+00:00' */;
/*!40014 SET @OLD_UNIQUE_CHECKS=@@UNIQUE_CHECKS, UNIQUE_CHECKS=0 */;
/*!40014 SET @OLD_FOREIGN_KEY_CHECKS=@@FOREIGN_KEY_CHECKS, FOREIGN_KEY_CHECKS=0 */;
/*!40101 SET @OLD_SQL_MODE=@@SQL_MODE, SQL_MODE='NO_AUTO_VALUE_ON_ZERO' */;
/*!40111 SET @OLD_SQL_NOTES=@@SQL_NOTES, SQL_NOTES=0 */;

CREATE DATABASE /*!32312 IF NOT EXISTS*/ `netmon` /*!40100 DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci */ /*!80016 DEFAULT ENCRYPTION='N' */;

USE `netmon`;
DROP TABLE IF EXISTS `audit_logs`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `audit_logs` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `created_at` datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  `user_id` int unsigned DEFAULT NULL,
  `username` varchar(50) DEFAULT NULL,
  `action` varchar(50) NOT NULL,
  `object_type` varchar(30) DEFAULT NULL,
  `object_id` varchar(50) DEFAULT NULL,
  `result` enum('success','failure') NOT NULL,
  `client_ip` varchar(45) DEFAULT NULL,
  `details` json DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_al_time` (`created_at`),
  KEY `idx_al_user_time` (`user_id`,`created_at`),
  KEY `idx_al_action` (`action`,`created_at`)
) ENGINE=InnoDB AUTO_INCREMENT=118 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `check_results`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `check_results` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `device_id` int unsigned NOT NULL,
  `checked_at` datetime(3) NOT NULL,
  `check_kind` enum('regular','retry','manual') NOT NULL DEFAULT 'regular',
  `method` enum('icmp','tcp','arp') NOT NULL,
  `success` tinyint(1) NOT NULL,
  `latency_avg_ms` decimal(8,2) DEFAULT NULL,
  `latency_min_ms` decimal(8,2) DEFAULT NULL,
  `latency_max_ms` decimal(8,2) DEFAULT NULL,
  `packet_loss_pct` tinyint unsigned NOT NULL,
  `status_after` enum('up','down','unknown') NOT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_cr_device_time` (`device_id`,`checked_at`),
  KEY `idx_cr_time` (`checked_at`),
  CONSTRAINT `fk_cr_device` FOREIGN KEY (`device_id`) REFERENCES `devices` (`id`) ON DELETE CASCADE,
  CONSTRAINT `chk_cr_loss` CHECK ((`packet_loss_pct` between 0 and 100))
) ENGINE=InnoDB AUTO_INCREMENT=11383 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `daily_summaries`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `daily_summaries` (
  `device_id` int unsigned NOT NULL,
  `summary_date` date NOT NULL,
  `latency_min_ms` decimal(8,2) DEFAULT NULL,
  `latency_avg_ms` decimal(8,2) DEFAULT NULL,
  `latency_max_ms` decimal(8,2) DEFAULT NULL,
  `avg_packet_loss` decimal(5,2) NOT NULL,
  `total_checks` int unsigned NOT NULL,
  `failed_checks` int unsigned NOT NULL,
  `uptime_pct` decimal(5,2) NOT NULL,
  PRIMARY KEY (`device_id`,`summary_date`),
  CONSTRAINT `fk_ds_device` FOREIGN KEY (`device_id`) REFERENCES `devices` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `devices`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `devices` (
  `id` int unsigned NOT NULL AUTO_INCREMENT,
  `name` varchar(100) NOT NULL,
  `hostname` varchar(255) DEFAULT NULL,
  `hostname_source` enum('dns','netbios','smb','mdns','dhcp','manual','snmp') DEFAULT NULL,
  `ip_address` varchar(45) NOT NULL,
  `device_type` varchar(50) NOT NULL,
  `location` varchar(100) DEFAULT NULL,
  `description` text,
  `mac_address` char(17) DEFAULT NULL,
  `mac_source` enum('manual','auto') DEFAULT NULL,
  `mac_observed` char(17) DEFAULT NULL,
  `check_method` enum('auto','icmp','tcp','arp') NOT NULL DEFAULT 'auto',
  `tcp_port` smallint unsigned DEFAULT NULL,
  `interval_seconds` int unsigned DEFAULT NULL,
  `is_active` tinyint(1) NOT NULL DEFAULT '1',
  `status` enum('up','down','unknown') NOT NULL DEFAULT 'unknown',
  `consecutive_failures` tinyint unsigned NOT NULL DEFAULT '0',
  `last_check_at` datetime(3) DEFAULT NULL,
  `last_connect_at` datetime(3) DEFAULT NULL,
  `last_method` enum('icmp','tcp','arp') DEFAULT NULL,
  `last_latency_ms` decimal(8,2) DEFAULT NULL,
  `last_packet_loss` tinyint unsigned DEFAULT NULL,
  `next_check_at` datetime(3) DEFAULT NULL,
  `manual_requested_at` datetime(3) DEFAULT NULL,
  `identity_checked_at` datetime(3) DEFAULT NULL,
  `created_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_devices_ip` (`ip_address`),
  KEY `idx_devices_status` (`status`),
  KEY `idx_devices_type` (`device_type`),
  KEY `idx_devices_location` (`location`),
  KEY `idx_devices_name` (`name`),
  KEY `idx_devices_due` (`is_active`,`next_check_at`),
  CONSTRAINT `chk_dev_intv` CHECK (((`interval_seconds` is null) or (`interval_seconds` >= 60))),
  CONSTRAINT `chk_dev_tcp` CHECK (((`check_method` <> _utf8mb4'tcp') or (`tcp_port` is not null)))
) ENGINE=InnoDB AUTO_INCREMENT=17 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `engine_heartbeat`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `engine_heartbeat` (
  `id` tinyint unsigned NOT NULL DEFAULT '1',
  `last_beat_at` datetime(3) NOT NULL,
  `hostname` varchar(100) DEFAULT NULL,
  `version` varchar(30) DEFAULT NULL,
  PRIMARY KEY (`id`),
  CONSTRAINT `chk_hb_single` CHECK ((`id` = 1))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `incidents`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `incidents` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `device_id` int unsigned DEFAULT NULL,
  `device_name` varchar(100) NOT NULL,
  `device_ip` varchar(45) NOT NULL,
  `first_failure_at` datetime(3) NOT NULL,
  `down_confirmed_at` datetime(3) NOT NULL,
  `recovered_at` datetime(3) DEFAULT NULL,
  `duration_seconds` int unsigned DEFAULT NULL,
  `note` varchar(255) DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_inc_device_time` (`device_id`,`first_failure_at`),
  KEY `idx_inc_open` (`recovered_at`),
  KEY `idx_inc_time` (`first_failure_at`),
  CONSTRAINT `fk_inc_device` FOREIGN KEY (`device_id`) REFERENCES `devices` (`id`) ON DELETE SET NULL
) ENGINE=InnoDB AUTO_INCREMENT=49 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `settings`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `settings` (
  `setting_key` varchar(64) NOT NULL,
  `setting_value` varchar(255) NOT NULL,
  `updated_by` int unsigned DEFAULT NULL,
  `updated_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`setting_key`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `users`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `users` (
  `id` int unsigned NOT NULL AUTO_INCREMENT,
  `username` varchar(50) NOT NULL,
  `password_hash` varchar(255) NOT NULL,
  `full_name` varchar(100) DEFAULT NULL,
  `role` enum('admin','operator','viewer') NOT NULL DEFAULT 'viewer',
  `is_active` tinyint(1) NOT NULL DEFAULT '1',
  `failed_login_count` tinyint unsigned NOT NULL DEFAULT '0',
  `locked_until` datetime DEFAULT NULL,
  `last_login_at` datetime DEFAULT NULL,
  `created_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_users_username` (`username`)
) ENGINE=InnoDB AUTO_INCREMENT=3 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40103 SET TIME_ZONE=@OLD_TIME_ZONE */;

/*!40101 SET SQL_MODE=@OLD_SQL_MODE */;
/*!40014 SET FOREIGN_KEY_CHECKS=@OLD_FOREIGN_KEY_CHECKS */;
/*!40014 SET UNIQUE_CHECKS=@OLD_UNIQUE_CHECKS */;
/*!40101 SET CHARACTER_SET_CLIENT=@OLD_CHARACTER_SET_CLIENT */;
/*!40101 SET CHARACTER_SET_RESULTS=@OLD_CHARACTER_SET_RESULTS */;
/*!40101 SET COLLATION_CONNECTION=@OLD_COLLATION_CONNECTION */;
/*!40111 SET SQL_NOTES=@OLD_SQL_NOTES */;


