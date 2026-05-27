-- =============================================================
-- СППВР — индексы (выполнять ПОСЛЕ 01_schema.sql)
-- Вынесено отдельно: векторный индекс строится долго,
-- удобно перестраивать независимо от схемы
-- =============================================================

-- -------------------------------------------------------------
-- Векторный индекс для косинусного поиска по чанкам
-- M — кол-во рёбер в графе (чем больше — точнее, но медленнее)
-- Для production рекомендуется M=32..64
-- -------------------------------------------------------------
ALTER TABLE document_chunks
    ADD VECTOR INDEX vidx_chunks_embedding (embedding)
        M=32;

-- Запрос к индексу выглядит так:
-- SELECT c.*, VEC_DISTANCE_COSINE(c.embedding, ?) AS score
-- FROM document_chunks c
-- WHERE c.document_id IN (
--     SELECT id FROM documents WHERE status = 'active'
-- )
-- ORDER BY score
-- LIMIT 10;


-- -------------------------------------------------------------
-- Full-text поиск по тексту чанков (fallback / гибридный режим)
-- Используется когда векторный поиск возвращает низкий score
-- -------------------------------------------------------------
ALTER TABLE document_chunks
    ADD FULLTEXT INDEX ftidx_chunks_text (chunk_text, section_title)
    WITH PARSER ngram;

-- Запрос:
-- SELECT *, MATCH(chunk_text, section_title) AGAINST (? IN BOOLEAN MODE) AS ft_score
-- FROM document_chunks
-- WHERE MATCH(chunk_text, section_title) AGAINST (? IN BOOLEAN MODE)
-- LIMIT 20;


-- -------------------------------------------------------------
-- Full-text поиск по документам (поиск в списке документов)
-- -------------------------------------------------------------
ALTER TABLE documents
    ADD FULLTEXT INDEX ftidx_documents_title (title, short_title, mkb_codes)
    WITH PARSER ngram;