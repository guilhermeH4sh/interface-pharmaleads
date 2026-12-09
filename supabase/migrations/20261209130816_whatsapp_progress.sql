CREATE OR REPLACE FUNCTION public.whatsapp_resumo()
RETURNS TABLE(confirmados bigint, indisponiveis bigint, sem_consulta bigint, inconclusivos bigint, consultados bigint)
LANGUAGE sql STABLE SECURITY INVOKER
SET search_path = ''
SET statement_timeout = '25s'
AS $$
  WITH leads AS (
    SELECT whatsapp_verificacao,
      CASE WHEN jsonb_typeof(dados_brutos->'whatsapp_consultas') = 'array'
        THEN dados_brutos->'whatsapp_consultas' ELSE '[]'::jsonb END AS consultas
    FROM public.pharmaleads
  )
  SELECT count(*) FILTER (WHERE whatsapp_verificacao->>'estado' = 'confirmado'),
    count(*) FILTER (WHERE whatsapp_verificacao->>'estado' = 'indisponivel'),
    count(*) FILTER (WHERE whatsapp_verificacao IS NULL AND jsonb_array_length(consultas) = 0),
    count(*) FILTER (WHERE EXISTS (
      SELECT 1 FROM jsonb_array_elements(consultas) AS consulta
      WHERE consulta->>'estado' = 'inconclusivo'
    )),
    count(*) FILTER (WHERE whatsapp_verificacao IS NOT NULL OR jsonb_array_length(consultas) > 0)
  FROM leads;
$$;
REVOKE ALL ON FUNCTION public.whatsapp_resumo() FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.whatsapp_resumo() TO authenticated, service_role;
NOTIFY pgrst, 'reload schema';
