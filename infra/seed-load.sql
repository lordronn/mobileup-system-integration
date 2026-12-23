-- Synthetic baseline for an empty load-test stand. No real issuance or user data.
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL TIME ZONE 'UTC';
CREATE TEMP TABLE fixture ON COMMIT DROP AS
SELECT ('10000000-0000-4000-8000-' || lpad(i::text, 12, '0'))::uuid AS id,
       ('20000000-0000-4000-8000-' || lpad(i::text, 12, '0'))::uuid AS intent,
       'user' || lpad((1 + (i - 1) % 16)::text, 2, '0') AS owner,
       'Учебная группа ' || i AS recipient,
       CASE WHEN i % 5 = 0 THEN 'Архивный'
            WHEN i % 2 = 0 THEN 'Обучение' ELSE 'Участие' END AS kind,
       CASE WHEN i % 5 = 0 THEN 'REJECTED' ELSE 'ISSUED' END AS status,
       CASE WHEN i % 5 = 0 THEN 'Тип сертификата не поддерживается внешней системой' END AS reason,
       CASE WHEN i % 5 <> 0 THEN 'LOAD-' || i END AS num,
       '2026-01-01 00:00:00+00'::timestamptz + i * interval '1 minute' AS t
FROM generate_series(1, 5000) AS i;

\if :app
INSERT INTO jobs (id, owner_id, request_id, recipient, type, status, created_at, updated_at,
                  accepted_at, completed_at, certificate_number, issued_at, issued_iso, rejection, observed_at)
SELECT id, owner, intent, recipient, kind, status, t - interval '2 seconds', t,
       t - interval '1 second', t, num, CASE WHEN num IS NOT NULL THEN t END,
       CASE WHEN num IS NOT NULL THEN to_char(t, 'YYYY-MM-DD"T"HH24:MI:SS"Z"') END, reason, t
FROM fixture;
INSERT INTO history (job_id, at, actor, action, message, public_message)
SELECT id, t - interval '2 seconds', owner, 'CREATED', 'Начальные данные', 'Задание принято приложением.'
FROM fixture;
INSERT INTO history (job_id, at, actor, action, message, public_message)
SELECT id, t, 'emulator', status, 'Начальные данные', coalesce(reason, 'Сертификат выдан.')
FROM fixture;
\else
INSERT INTO operations (id,recipient,type,status,accepted_at,execute_after,rejection)
SELECT id, recipient, kind, status, t - interval '1 second', t, reason FROM fixture;
INSERT INTO certificates (operation_id,number,issued_at)
SELECT id, num, t FROM fixture WHERE num IS NOT NULL;
\endif
COMMIT;
