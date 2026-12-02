CREATE OR REPLACE FUNCTION public.leads_resumo()
 RETURNS TABLE("totalLeads" bigint, qualificados bigint, "emContato" bigint, estados bigint)
 LANGUAGE sql
 STABLE
 SET search_path TO ''
 SET statement_timeout TO '25s'
AS $function$
  SELECT count(*),
    count(*) FILTER (WHERE crm_included IS NOT FALSE AND crm_status = 'Qualificado'),
    count(*) FILTER (WHERE crm_included IS NOT FALSE AND crm_status IN ('Em contato', 'Respondido')),
    count(DISTINCT uf_prospeccao) FILTER (WHERE uf_prospeccao = ANY(ARRAY[
      'AC','AL','AP','AM','BA','CE','DF','ES','GO','MA','MT','MS','MG','PA','PB','PR','PE','PI','RJ','RN','RS','RO','RR','SC','SP','SE','TO']))
  FROM public.pharmaleads;
$function$
;
REVOKE ALL ON FUNCTION public.leads_resumo() FROM PUBLIC,anon,authenticated;
GRANT EXECUTE ON FUNCTION public.leads_resumo() TO authenticated,service_role;
