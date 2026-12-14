"""Contatos de site: evidência por domínio, deduplicação e gravação otimista."""
from __future__ import annotations

from copy import deepcopy
from .buscar_emails_sites import dominio, normalizar
from .config import ErroPharmaLeads
from .enriquecedor import emails_publicos, url_publica
from .whatsapp_check import published


def merge_evidence(previous, incoming):
    """Evita que uma coleta posterior apague contatos complementares já salvos."""
    previous = previous if isinstance(previous, dict) else {}
    incoming = incoming if isinstance(incoming, dict) else {}
    merged = {**deepcopy(previous), **deepcopy(incoming)}
    for key in ('emails', 'whatsapp_links', 'evidencias'):
        values, seen = [], set()
        for source in (previous, incoming):
            collection = source.get(key) or []
            collection = collection if isinstance(collection, list) else []
            if key == 'whatsapp_links':
                collection = [source.get('whatsapp_link'), *collection]
            for value in collection:
                if key == 'emails' and isinstance(value, str):
                    identity = value.casefold()
                elif key == 'whatsapp_links' and isinstance(value, str):
                    identity = published(value) or value
                elif key == 'evidencias' and isinstance(value, dict):
                    identity = tuple(sorted((str(k), str(v)) for k, v in value.items()))
                else:
                    continue
                if identity not in seen:
                    seen.add(identity)
                    values.append(deepcopy(value))
        merged[key] = values
    merged['whatsapp_link'] = previous.get('whatsapp_link') or incoming.get('whatsapp_link') or ''
    merged['redes_sociais'] = {**(previous.get('redes_sociais') or {}), **(incoming.get('redes_sociais') or {})}
    return merged


def verified_contacts(site, results):
    """Só promove valores extraídos e com fonte no domínio vinculado ao lead."""
    host = dominio(site)
    emails, phones, sources = {}, {}, []
    for result in results:
        valid_emails = {x.casefold() for x in emails_publicos(', '.join(result.get('emails') or []))}
        valid_phones = {p for link in result.get('whatsapp_links') or [] if (p := published(link))}
        for source in result.get('evidencias') or []:
            if not isinstance(source, dict) or not all(isinstance(source.get(k), str) for k in ('campo', 'valor', 'url')):
                continue
            field, value, url = (source[k] for k in ('campo', 'valor', 'url'))
            if not url_publica(url) or dominio(url) != host:
                continue
            if field == 'email' and value.casefold() in valid_emails:
                value = value.casefold()
                emails[value] = value
            elif field == 'whatsapp_link' and (phone := published(value)) in valid_phones:
                value = 'https://wa.me/' + phone
                phones[phone] = value
            else:
                continue
            evidence = {'campo': field, 'valor': value, 'url': url}
            if evidence not in sources:
                sources.append(evidence)
    return list(emails), list(phones.values()), sources


def merge_patch(row, site, results, audit):
    if normalizar(row.get('site') or '') != normalizar(site) or not url_publica(site):
        return None, {'skipped_site_changed': 1}
    emails, links, sources = verified_contacts(site, results)
    raw = deepcopy(row.get('dados_brutos') or {})
    if not isinstance(raw, dict):
        raise ErroPharmaLeads('Metadados do lead inválidos; nada sobrescrito.')
    old_evidence = raw.get('enriquecimento_site') or {}
    if not isinstance(old_evidence, dict):
        raise ErroPharmaLeads('Evidência anterior inválida; nada sobrescrito.')
    evidence = deepcopy(old_evidence)
    previous_emails = [e.strip() for e in (row.get('emails') or '').split(',') if e.strip()]
    seen = {e.casefold() for e in previous_emails}
    added_emails = [e for e in emails if e.casefold() not in seen]
    previous_links = evidence.get('whatsapp_links') or []
    if not isinstance(previous_links, list):
        raise ErroPharmaLeads('Links anteriores inválidos; nada sobrescrito.')
    combined = {}
    for link in [row.get('whatsapp_link'), evidence.get('whatsapp_link'), *previous_links]:
        if isinstance(link, str) and (phone := published(link)):
            combined.setdefault(phone, link)
    added_links = [link for link in links if published(link) not in combined]
    for link in links:
        combined.setdefault(published(link), link)
    if emails or links:
        old_emails = evidence.get('emails') or []
        old_sources = evidence.get('evidencias') or []
        if not isinstance(old_emails, list) or not isinstance(old_sources, list):
            raise ErroPharmaLeads('Fontes anteriores inválidas; nada sobrescrito.')
        all_emails = list(dict.fromkeys([*(x.casefold() for x in old_emails if isinstance(x, str)), *emails]))
        all_sources = deepcopy(old_sources)
        for source in sources:
            if source not in all_sources:
                all_sources.append(source)
        evidence.update(emails=all_emails, whatsapp_links=list(combined.values()),
                        whatsapp_link=evidence.get('whatsapp_link') or next(iter(combined.values()), ''),
                        evidencias=all_sources)
        raw['enriquecimento_site'] = evidence
    # Um único checkpoint por URL/mecanismo/versão, sem histórico duplicado por tentativa.
    checkpoint = raw.get('site_complemento') or {}
    if (isinstance(checkpoint, dict) and audit.get('run_id')
            and checkpoint.get('run_id') == audit['run_id'] and checkpoint.get('site') == normalizar(site)):
        audit = {**audit, 'checked_at': checkpoint.get('checked_at', audit['checked_at'])}
    raw['site_complemento'] = {**audit, 'site': normalizar(site), 'version': 1}
    new_email = ', '.join([*previous_emails, *added_emails])
    whatsapp = row.get('whatsapp_link') or next(iter(combined.values()), '')
    metrics = {'emails_added': len(added_emails), 'whatsapp_added': len(added_links)}
    if (new_email == (row.get('emails') or '') and whatsapp == (row.get('whatsapp_link') or '')
            and raw == (row.get('dados_brutos') or {})):
        return None, {**metrics, 'unchanged': 1}
    patch = {'emails': new_email, 'whatsapp_link': whatsapp, 'dados_brutos': raw,
             'score_contato': sum(bool(x) for x in (row.get('telefone'), row.get('site'), new_email))}
    return patch, metrics


def apply_contacts(client, key, site, results, audit, *, apply=True):
    for _ in range(4):
        rows = client._requisicao(parametros={'chave': 'eq.' + key,
            'select': 'chave,site,telefone,emails,whatsapp_link,dados_brutos,score_contato', 'limit': '1'})
        if not rows:
            return {'skipped_missing': 1}
        row = rows[0]
        patch, metrics = merge_patch(row, site, results, audit)
        if patch is None:
            return metrics
        if not apply:
            return {**metrics, 'would_update': 1}
        before = {k: row.get(k) for k in ('site', 'emails', 'whatsapp_link', 'dados_brutos')}
        done = client._requisicao('POST', dados={'p_chave': key, 'p_before': before, 'p_after': patch},
                                  recurso='rpc/pharmaleads_merge_site_contacts', prefer='return=representation')
        if done is True:
            return {**metrics, 'updated': 1}
        # Conflito ou resposta perdida: relê/mescla; nunca substitui edições recentes.
    raise ErroPharmaLeads('Lead alterado durante a mesclagem; retome sem duplicação.')
