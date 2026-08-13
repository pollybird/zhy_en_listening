-- 数据库与应用账号初始化（需以 MySQL/MariaDB 管理员身份执行）
-- 用法： sudo mysql < scripts/db_setup.sql
CREATE DATABASE IF NOT EXISTS enlistening
  DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

-- 创建应用专用账号（本地开发用，密码可自行修改并同步到 .env）
CREATE USER IF NOT EXISTS 'enlistening'@'localhost' IDENTIFIED BY 'enlistening123';
CREATE USER IF NOT EXISTS 'enlistening'@'127.0.0.1' IDENTIFIED BY 'enlistening123';
GRANT ALL PRIVILEGES ON enlistening.* TO 'enlistening'@'localhost';
GRANT ALL PRIVILEGES ON enlistening.* TO 'enlistening'@'127.0.0.1';
FLUSH PRIVILEGES;
