-- =============================================================
-- СППВР — начальный пользователь-администратор
-- Выполняется ОДИН РАЗ при первом старте БД
--
-- Пароль по умолчанию: admin123
--
-- =============================================================

INSERT IGNORE INTO users (username, email, password_hash, is_active, is_superuser)
VALUES (
    'admin',
    'admin@sppvr.local',
    -- bcrypt hash of 'admin123', cost factor 12
    '$2b$12$LQv3c1yqBWVHxkd0LHAkCOYz6TtxMQJqhN8/LewdBPj4J/HS.iK8i',
    TRUE,
    TRUE
);