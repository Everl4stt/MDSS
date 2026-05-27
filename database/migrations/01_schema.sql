-- =============================================================
-- СППВР — Система поддержки принятия врачебных решений
-- Schema v1: таблицы документов, чанков и пользователей
-- MariaDB 11.7+
-- =============================================================

SET NAMES utf8mb4;

-- -------------------------------------------------------------
-- Таблица пользователей (только для доступа к админке)
-- -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    username      VARCHAR(64)     NOT NULL,
    password_hash VARCHAR(255)    NOT NULL,   -- bcrypt
    is_active     BOOLEAN         NOT NULL DEFAULT TRUE,
    is_superuser  BOOLEAN         NOT NULL DEFAULT FALSE,
    created_at    DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at    DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP
                                            ON UPDATE CURRENT_TIMESTAMP,

    PRIMARY KEY (id),
    UNIQUE KEY uq_users_username (username),
    UNIQUE KEY uq_users_email    (email)
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_unicode_ci;


-- -------------------------------------------------------------
-- Мета-информация о документах
-- Хранит «паспорт» каждого PDF: откуда взят, каков статус
-- -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS documents (
    id              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    title           VARCHAR(512)    NOT NULL COMMENT 'Название клинической рекомендации',
    short_title     VARCHAR(255)        NULL COMMENT 'Краткое наименование / аббревиатура',
    mkb_codes       VARCHAR(512)        NULL COMMENT 'МКБ-10 коды через запятую, напр. "A00,A01"',
    source_url      VARCHAR(2048)       NULL COMMENT 'URL страницы на cr.minzdrav.gov.ru',
    minzdrav_id     VARCHAR(64)         NULL COMMENT 'ID документа на портале Минздрава',
    year            SMALLINT UNSIGNED   NULL COMMENT 'Год утверждения рекомендации',
    version         VARCHAR(32)         NULL COMMENT 'Версия документа (напр. "2024")',
    file_hash       CHAR(64)        NOT NULL COMMENT 'SHA-256 от исходного PDF',
    file_size_bytes BIGINT UNSIGNED     NULL,
    status          ENUM(
                        'pending',    -- загружен, ожидает индексации
                        'indexing',   -- идёт индексация прямо сейчас
                        'active',     -- проиндексирован, доступен для поиска
                        'error',      -- ошибка при индексации
                        'deleted'     -- мягкое удаление
                    )               NOT NULL DEFAULT 'pending',
    error_message   TEXT                NULL COMMENT 'Подробности ошибки индексации',
    uploaded_by     BIGINT UNSIGNED     NULL COMMENT 'FK → users.id, NULL если загружен скриптом',
    uploaded_at     DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    indexed_at      DATETIME            NULL COMMENT 'Момент успешного завершения индексации',
    updated_at      DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP
                                            ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_documents_minzdrav_id (minzdrav_id),
    KEY        idx_documents_status     (status),
    KEY        idx_documents_mkb_codes  (mkb_codes(64)),

    CONSTRAINT fk_documents_uploaded_by
        FOREIGN KEY (uploaded_by) REFERENCES users (id)
        ON DELETE SET NULL
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_unicode_ci;


-- -------------------------------------------------------------
-- Сырое содержимое документов
-- -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS document_raws (
    id              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    document_id     BIGINT UNSIGNED NOT NULL,
    raw_pdf         LONGBLOB            NULL COMMENT 'Исходный PDF-файл в бинарном виде',
    extracted_text  LONGTEXT            NULL COMMENT 'Текст после парсинга PDF, до чанкинга',
    parse_meta      JSON                NULL COMMENT 'Метаданные парсинга: кол-во стр., кодировка и т.д.',
    created_at      DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP
                                            ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_document_raws_document_id (document_id),

    CONSTRAINT fk_document_raws_document
        FOREIGN KEY (document_id) REFERENCES documents (id)
        ON DELETE CASCADE
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_unicode_ci;


-- -------------------------------------------------------------
-- Чанки документов с векторными эмбеддингами
-- VECTOR(1024) — размерность multilingual-e5-large-instruct
-- -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS document_chunks (
    id              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    document_id     BIGINT UNSIGNED NOT NULL,
    chunk_index     INT UNSIGNED    NOT NULL COMMENT 'Порядковый номер чанка в документе (с 0)',
    page_start      SMALLINT UNSIGNED   NULL COMMENT 'Первая страница PDF, откуда взят чанк',
    page_end        SMALLINT UNSIGNED   NULL COMMENT 'Последняя страница (если чанк spans pages)',
    section_code    VARCHAR(32)         NULL COMMENT 'Код раздела КР, напр. "3.1", "А15.01.001"',
    section_title   VARCHAR(512)        NULL COMMENT 'Заголовок раздела',
    udd_level       TINYINT UNSIGNED    NULL COMMENT 'Уровень достоверности доказательств (1-5)',
    uur_level       TINYINT UNSIGNED    NULL COMMENT 'Уровень убедительности рекомендации (A/B/C → 1/2/3)',
    chunk_text      TEXT            NOT NULL COMMENT 'Исходный текст чанка (для отображения пользователю)',
    chunk_text_norm TEXT                NULL COMMENT 'Нормализованный текст (lower, без спецсимволов) для поиска',
    token_count     INT UNSIGNED        NULL COMMENT 'Примерное кол-во токенов в чанке',
    -- Вектор: 1024 измерения, multilingual-e5-large-instruct
    embedding       VECTOR(1024)        NULL COMMENT 'L2-нормированный вектор эмбеддинга',
    created_at      DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_chunks_document_id  (document_id),
    KEY idx_chunks_section_code (section_code),
    KEY idx_chunks_udd_uur      (udd_level, uur_level),

    CONSTRAINT fk_chunks_document
        FOREIGN KEY (document_id) REFERENCES documents (id)
        ON DELETE CASCADE
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_unicode_ci;


-- -------------------------------------------------------------
-- История диалогов (для тестового чата в админке и аудита)
-- -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS chat_sessions (
    id          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    user_id     BIGINT UNSIGNED     NULL COMMENT 'NULL = анонимный запрос через тестовый чат',
    session_key CHAR(36)        NOT NULL COMMENT 'UUID сессии',
    created_at  DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP
                                        ON UPDATE CURRENT_TIMESTAMP,

    PRIMARY KEY (id),
    UNIQUE KEY uq_chat_sessions_key (session_key),
    KEY        idx_chat_sessions_user (user_id),

    CONSTRAINT fk_chat_sessions_user
        FOREIGN KEY (user_id) REFERENCES users (id)
        ON DELETE SET NULL
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_unicode_ci;


CREATE TABLE IF NOT EXISTS chat_messages (
    id              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    session_id      BIGINT UNSIGNED NOT NULL,
    role            ENUM('user', 'assistant') NOT NULL,
    content         TEXT            NOT NULL,
    retrieved_chunk_ids JSON            NULL COMMENT 'Массив chunk.id, использованных при генерации',
    retrieval_scores    JSON            NULL COMMENT 'Соответствующие cosine similarity scores',
    llm_provider        VARCHAR(64)     NULL COMMENT 'gigachat / yandexgpt / etc.',
    prompt_tokens       INT UNSIGNED    NULL,
    completion_tokens   INT UNSIGNED    NULL,
    created_at      DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_chat_messages_session (session_id),
    CONSTRAINT fk_chat_messages_session
        FOREIGN KEY (session_id) REFERENCES chat_sessions (id)
        ON DELETE CASCADE
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_unicode_ci;