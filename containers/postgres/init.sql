-- The three databases of the factory's supporting services, each with its own user
-- (user manual §3.3; the names and passwords match .env.example). Run once, by the
-- optional `postgres` service (Compose profile `localdb`), on its first start.
CREATE USER factory WITH PASSWORD 'factory';
CREATE DATABASE factory OWNER factory;
CREATE USER litellm WITH PASSWORD 'litellm';
CREATE DATABASE litellm OWNER litellm;
CREATE USER langfuse WITH PASSWORD 'langfuse';
CREATE DATABASE langfuse OWNER langfuse;
