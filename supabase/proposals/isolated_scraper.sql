-- PROPOSTA NÃO APLICADA. Somente projeto zofekhywrxlgziqcfeml.
-- Transformar em migration via Supabase CLI após revisão e teste local.
BEGIN;
SET LOCAL lock_timeout = '2s';
SET LOCAL statement_timeout = '8s';
DO $$ BEGIN
  IF to_regclass('public.pharmaleads') IS NULL OR EXISTS (
    SELECT 1 FROM pg_tables WHERE schemaname='public' AND tablename<>'pharmaleads'
  ) THEN RAISE EXCEPTION 'Banco inesperado: instalação recusada'; END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='pharmaleads_collector') THEN
    RAISE EXCEPTION 'Role já existe: revisar sua origem e permissões antes de instalar';
  END IF;
END $$;

-- Senha não fica no repositório. LOGIN será habilitado no provisionamento aprovado.
CREATE ROLE pharmaleads_collector NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB
  NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 2;
ALTER ROLE pharmaleads_collector SET statement_timeout = '8s';
ALTER ROLE pharmaleads_collector SET lock_timeout = '2s';
ALTER ROLE pharmaleads_collector SET idle_in_transaction_session_timeout = '15s';
ALTER ROLE pharmaleads_collector SET transaction_timeout = '15s';
GRANT CONNECT ON DATABASE postgres TO pharmaleads_collector;
GRANT USAGE ON SCHEMA public TO pharmaleads_collector;
GRANT SELECT ON public.pharmaleads TO pharmaleads_collector;
GRANT INSERT (chave,nome,segmento,categoria,endereco,local_busca,telefone,
  telefone_normalizado,celular,whatsapp_link,site,emails,score_contato,latitude,
  longitude,avaliacao,qtd_avaliacoes,status_maps,situacao,link,dados_brutos,
  primeira_coleta,ultima_coleta) ON public.pharmaleads TO pharmaleads_collector;
GRANT UPDATE (nome,segmento,categoria,endereco,local_busca,telefone,
  telefone_normalizado,site,latitude,longitude,avaliacao,qtd_avaliacoes,status_maps,
  situacao,link,dados_brutos,ultima_coleta) ON public.pharmaleads TO pharmaleads_collector;

-- Mantém a regra do usuário do painel e adiciona somente a identidade do coletor.
ALTER POLICY pharmaleads_uid_restrito ON public.pharmaleads
  USING (current_user='pharmaleads_collector' OR (SELECT auth.uid())='677ed1e4-3e73-4f2c-951f-e77386f305da'::uuid)
  WITH CHECK (current_user='pharmaleads_collector' OR (SELECT auth.uid())='677ed1e4-3e73-4f2c-951f-e77386f305da'::uuid);
CREATE POLICY pharmaleads_collector_access ON public.pharmaleads
  TO pharmaleads_collector USING (true)
  WITH CHECK (dados_brutos->>'fonte_dados'='Google Maps' AND chave NOT LIKE 'receita:%');
GRANT EXECUTE ON FUNCTION public.pharmaleads_uf(text,text,jsonb),
  public.pharmaleads_tem_email_publico(text), public.atualizar_uf_prospeccao(),
  public.pharmaleads_atualizar_email_publico() TO pharmaleads_collector;

CREATE SCHEMA pharmaleads_ops;
REVOKE ALL ON SCHEMA pharmaleads_ops FROM PUBLIC,anon,authenticated;
GRANT USAGE ON SCHEMA pharmaleads_ops TO pharmaleads_collector;
CREATE TABLE pharmaleads_ops.control (
  id integer PRIMARY KEY CHECK (id=1),
  project_ref text NOT NULL CHECK (project_ref='zofekhywrxlgziqcfeml'),
  enabled boolean NOT NULL DEFAULT false
);
INSERT INTO pharmaleads_ops.control VALUES (1,'zofekhywrxlgziqcfeml',false);
CREATE TABLE pharmaleads_ops.city_progress (
  city text PRIMARY KEY,
  completed boolean NOT NULL DEFAULT false,
  attempts integer NOT NULL DEFAULT 0,
  retry_after timestamptz NOT NULL DEFAULT now(),
  inserted integer NOT NULL DEFAULT 0,
  updated integer NOT NULL DEFAULT 0,
  touched_at timestamptz NOT NULL DEFAULT now()
);
REVOKE ALL ON ALL TABLES IN SCHEMA pharmaleads_ops FROM PUBLIC,anon,authenticated;
ALTER TABLE pharmaleads_ops.control ENABLE ROW LEVEL SECURITY;
ALTER TABLE pharmaleads_ops.city_progress ENABLE ROW LEVEL SECURITY;
GRANT SELECT ON pharmaleads_ops.control TO pharmaleads_collector;
GRANT SELECT,INSERT,UPDATE ON pharmaleads_ops.city_progress TO pharmaleads_collector;
CREATE POLICY collector_control ON pharmaleads_ops.control FOR SELECT TO pharmaleads_collector USING (true);
CREATE POLICY collector_progress ON pharmaleads_ops.city_progress TO pharmaleads_collector USING (true) WITH CHECK (true);
COMMIT;
