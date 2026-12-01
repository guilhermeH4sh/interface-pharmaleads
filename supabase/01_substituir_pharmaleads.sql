BEGIN;

DO $$
BEGIN
  IF to_regclass('pharmaleads_ops.control') IS NULL THEN
    RAISE EXCEPTION 'Identidade do banco não comprovada; substituição recusada';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pharmaleads_ops.control
                 WHERE id=1 AND project_ref='zofekhywrxlgziqcfeml')
     OR EXISTS (SELECT 1 FROM pg_tables WHERE schemaname='public' AND tablename<>'pharmaleads') THEN
    RAISE EXCEPTION 'Banco exclusivo PharmaLeads não confirmado';
  END IF;
END $$;

-- Substitui somente public.pharmaleads. Sem CASCADE: se outra tabela depender
-- dela, o PostgreSQL interrompe a operação em vez de alterar essa dependência.
DROP TABLE IF EXISTS public.pharmaleads;

CREATE TABLE public.pharmaleads (
  chave text PRIMARY KEY,
  nome text NOT NULL DEFAULT '',
  segmento text NOT NULL DEFAULT '',
  categoria text NOT NULL DEFAULT '',
  endereco text NOT NULL DEFAULT '',
  local_busca text NOT NULL DEFAULT '',
  telefone text NOT NULL DEFAULT '',
  telefone_normalizado text NOT NULL DEFAULT '',
  celular integer NOT NULL DEFAULT 0,
  whatsapp_link text NOT NULL DEFAULT '',
  site text NOT NULL DEFAULT '',
  emails text NOT NULL DEFAULT '',
  score_contato integer NOT NULL DEFAULT 0,
  latitude text NOT NULL DEFAULT '',
  longitude text NOT NULL DEFAULT '',
  avaliacao text NOT NULL DEFAULT '',
  qtd_avaliacoes text NOT NULL DEFAULT '',
  status_maps text NOT NULL DEFAULT '',
  situacao text NOT NULL DEFAULT '',
  link text NOT NULL DEFAULT '',
  dados_brutos jsonb NOT NULL DEFAULT '{}'::jsonb,
  primeira_coleta timestamptz,
  ultima_coleta timestamptz
);

COMMIT;
