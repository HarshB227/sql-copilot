-- Runs once, on first container start (empty data volume).
CREATE DATABASE copilot_test;

CREATE ROLE copilot_ro LOGIN PASSWORD 'copilot_ro'
  NOSUPERUSER NOCREATEDB NOCREATEROLE;
ALTER ROLE copilot_ro SET default_transaction_read_only = on;
ALTER ROLE copilot_ro SET statement_timeout = '10s';
ALTER ROLE copilot_ro SET search_path = analytics;
ALTER ROLE copilot_ro CONNECTION LIMIT 5;
ALTER ROLE copilot_ro SET temp_file_limit = '64MB';

REVOKE ALL ON DATABASE copilot FROM PUBLIC;
REVOKE ALL ON DATABASE copilot_test FROM PUBLIC;
GRANT CONNECT ON DATABASE copilot TO copilot_ro;
GRANT CONNECT ON DATABASE copilot_test TO copilot_ro;
