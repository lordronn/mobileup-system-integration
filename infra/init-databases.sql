-- Executed by the official Postgres image only when creating a fresh cluster.
\set ON_ERROR_STOP on
\getenv app_password APP_DB_PASSWORD
\getenv emu_password EMU_DB_PASSWORD
CREATE ROLE certapp LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'app_password';
CREATE ROLE certemu LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'emu_password';
CREATE DATABASE certapp OWNER certapp;
CREATE DATABASE certemu OWNER certemu;
REVOKE CONNECT, TEMPORARY ON DATABASE certapp, certemu, postgres, template1 FROM PUBLIC;
GRANT CONNECT ON DATABASE certapp TO certapp;
GRANT CONNECT ON DATABASE certemu TO certemu;
