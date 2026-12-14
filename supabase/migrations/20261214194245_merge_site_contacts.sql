-- CAS por corpo JSON evita filtros/URLs enormes e preserva edições concorrentes.
-- Invoker: não eleva privilégios nem contorna as políticas da carteira.
CREATE OR REPLACE FUNCTION public.pharmaleads_merge_site_contacts(
    p_chave text, p_before jsonb, p_after jsonb
) RETURNS boolean LANGUAGE plpgsql SECURITY INVOKER SET search_path = '' AS $$
DECLARE touched integer;
BEGIN
    IF jsonb_typeof(p_before) IS DISTINCT FROM 'object'
       OR jsonb_typeof(p_after) IS DISTINCT FROM 'object'
       OR NOT (p_before ?& ARRAY['site','emails','whatsapp_link','dados_brutos'])
       OR NOT (p_after ?& ARRAY['emails','whatsapp_link','dados_brutos','score_contato'])
       OR (p_after - ARRAY['emails','whatsapp_link','dados_brutos','score_contato']) <> '{}'::jsonb
       OR jsonb_typeof(p_after->'dados_brutos') IS DISTINCT FROM 'object'
       OR length(p_chave) > 2048 THEN
        RAISE EXCEPTION 'Invalid site contact merge';
    END IF;
    UPDATE public.pharmaleads SET
        emails = p_after->>'emails', whatsapp_link = p_after->>'whatsapp_link',
        dados_brutos = p_after->'dados_brutos', score_contato = (p_after->>'score_contato')::integer
    WHERE chave = p_chave
      AND site IS NOT DISTINCT FROM (p_before->>'site')
      AND emails IS NOT DISTINCT FROM (p_before->>'emails')
      AND whatsapp_link IS NOT DISTINCT FROM (p_before->>'whatsapp_link')
      AND coalesce(dados_brutos, 'null'::jsonb) IS NOT DISTINCT FROM (p_before->'dados_brutos');
    GET DIAGNOSTICS touched = ROW_COUNT;
    RETURN touched = 1;
END;
$$;
REVOKE ALL ON FUNCTION public.pharmaleads_merge_site_contacts(text,jsonb,jsonb) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.pharmaleads_merge_site_contacts(text,jsonb,jsonb) TO authenticated;
