-- PROPOSTA NÃO APLICADA. Somente projeto zofekhywrxlgziqcfeml.
-- Revisar em staging/local com PostgreSQL antes de promover para supabase/migrations/.
SET lock_timeout = '3s';
SET statement_timeout = '25s';

CREATE OR REPLACE FUNCTION public.pharmaleads_upsert_batch(payload jsonb)
RETURNS TABLE(inserted_count integer, total_count integer)
LANGUAGE plpgsql
SET search_path TO ''
AS $$
DECLARE
  v_inserted integer := 0;
  v_total integer := coalesce(jsonb_array_length(payload), 0);
BEGIN
  IF v_total = 0 THEN
    RETURN QUERY SELECT 0, 0;
    RETURN;
  END IF;

  WITH rows_in AS (
    SELECT *
    FROM jsonb_populate_recordset(NULL::public.pharmaleads, payload)
  ),
  upserted AS (
    INSERT INTO public.pharmaleads (
      chave, nome, segmento, categoria, endereco, local_busca,
      telefone, telefone_normalizado, celular, whatsapp_link,
      site, emails, score_contato, latitude, longitude,
      avaliacao, qtd_avaliacoes, status_maps, situacao, link,
      dados_brutos, primeira_coleta, ultima_coleta
    )
    SELECT
      r.chave,
      coalesce(r.nome, ''),
      coalesce(r.segmento, ''),
      coalesce(r.categoria, ''),
      coalesce(r.endereco, ''),
      coalesce(r.local_busca, ''),
      coalesce(r.telefone, ''),
      coalesce(r.telefone_normalizado, ''),
      coalesce(r.celular, 0),
      coalesce(r.whatsapp_link, ''),
      coalesce(r.site, ''),
      coalesce(r.emails, ''),
      coalesce(r.score_contato, 0),
      coalesce(r.latitude, ''),
      coalesce(r.longitude, ''),
      coalesce(r.avaliacao, ''),
      coalesce(r.qtd_avaliacoes, ''),
      coalesce(r.status_maps, ''),
      coalesce(r.situacao, ''),
      coalesce(r.link, ''),
      coalesce(r.dados_brutos, '{}'::jsonb),
      r.primeira_coleta,
      r.ultima_coleta
    FROM rows_in r
    ON CONFLICT (chave) DO UPDATE SET
      nome = coalesce(nullif(excluded.nome, ''), public.pharmaleads.nome),
      segmento = coalesce(nullif(excluded.segmento, ''), public.pharmaleads.segmento),
      categoria = coalesce(nullif(excluded.categoria, ''), public.pharmaleads.categoria),
      endereco = coalesce(nullif(excluded.endereco, ''), public.pharmaleads.endereco),
      local_busca = coalesce(nullif(excluded.local_busca, ''), public.pharmaleads.local_busca),
      telefone = coalesce(nullif(excluded.telefone, ''), public.pharmaleads.telefone),
      telefone_normalizado = coalesce(nullif(excluded.telefone_normalizado, ''), public.pharmaleads.telefone_normalizado),
      celular = CASE
        WHEN coalesce(excluded.telefone, '') <> '' THEN excluded.celular
        ELSE public.pharmaleads.celular
      END,
      whatsapp_link = coalesce(nullif(excluded.whatsapp_link, ''), public.pharmaleads.whatsapp_link),
      site = coalesce(nullif(excluded.site, ''), public.pharmaleads.site),
      emails = (
        SELECT coalesce(string_agg(DISTINCT addr, ', '), '')
        FROM unnest(
          string_to_array(
            concat_ws(', ', nullif(public.pharmaleads.emails, ''), nullif(excluded.emails, '')),
            ','
          )
        ) AS raw(addr_raw)
        CROSS JOIN LATERAL (SELECT trim(addr_raw) AS addr) trimmed
        WHERE addr <> '' AND public.pharmaleads_tem_email_publico(addr)
      ),
      score_contato = (
        (CASE WHEN coalesce(nullif(excluded.telefone, ''), public.pharmaleads.telefone) <> '' THEN 1 ELSE 0 END) +
        (CASE WHEN coalesce(nullif(excluded.site, ''), public.pharmaleads.site) <> '' THEN 1 ELSE 0 END) +
        (CASE WHEN public.pharmaleads_tem_email_publico(
          concat_ws(', ', nullif(public.pharmaleads.emails, ''), nullif(excluded.emails, ''))
        ) THEN 1 ELSE 0 END)
      ),
      latitude = coalesce(nullif(excluded.latitude, ''), public.pharmaleads.latitude),
      longitude = coalesce(nullif(excluded.longitude, ''), public.pharmaleads.longitude),
      avaliacao = coalesce(nullif(excluded.avaliacao, ''), public.pharmaleads.avaliacao),
      qtd_avaliacoes = coalesce(nullif(excluded.qtd_avaliacoes, ''), public.pharmaleads.qtd_avaliacoes),
      status_maps = coalesce(nullif(excluded.status_maps, ''), public.pharmaleads.status_maps),
      situacao = coalesce(nullif(excluded.situacao, ''), public.pharmaleads.situacao),
      link = coalesce(nullif(excluded.link, ''), public.pharmaleads.link),
      dados_brutos = coalesce(public.pharmaleads.dados_brutos, '{}'::jsonb) || coalesce(excluded.dados_brutos, '{}'::jsonb),
      primeira_coleta = coalesce(public.pharmaleads.primeira_coleta, excluded.primeira_coleta),
      ultima_coleta = greatest(public.pharmaleads.ultima_coleta, excluded.ultima_coleta)
    RETURNING (xmax = 0) AS was_inserted
  )
  SELECT count(*) FILTER (WHERE was_inserted)::integer INTO v_inserted
  FROM upserted;

  RETURN QUERY SELECT v_inserted, v_total;
END;
$$;

REVOKE ALL ON FUNCTION public.pharmaleads_upsert_batch(jsonb) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.pharmaleads_upsert_batch(jsonb) TO authenticated, service_role;

-- Índice de cobertura para acelerar public.leads_resumo() na leitura dos cards do topo:
-- Executar fora de transação em produção:
CREATE INDEX CONCURRENTLY IF NOT EXISTS pharmaleads_resumo_idx
  ON public.pharmaleads (uf_prospeccao, crm_included, crm_status);
