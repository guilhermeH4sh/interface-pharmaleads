import { CAPITAIS, entradaNacional } from './cobertura.mjs';

const SUPABASE_URL = 'https://zofekhywrxlgziqcfeml.supabase.co';
const COLLECTOR_URL = 'https://pharmaleads-collector.onrender.com';
const PUBLISHABLE_KEY = 'sb_publishable_VLIpMJUE-4xZFw3_wsjVZQ_mibDoMlb';
const AUTHORIZED_USER_ID = '677ed1e4-3e73-4f2c-951f-e77386f305da';
const TERMS = { varejo: 3, manipulacao: 1, homeopatia: 1, veterinaria: 1, distribuidoras: 2 };

function respond(res, status, body) { return res.status(status).json(body); }
function header(req, name) { return req.headers?.[name] || req.headers?.[name.toLowerCase()] || ''; }

export function validateInput(body) {
  if (!body || typeof body !== 'object') throw new Error('Configuração inválida.');
  if (body.cobertura === 'piloto_sites') {
    const limit = body.limite ?? 200;
    if (!Number.isInteger(limit) || limit < 1 || limit > 200) throw new Error('O piloto aceita de 1 a 200 sites.');
    const pilotId = body.pilotId ?? crypto.randomUUID();
    if (typeof pilotId !== 'string' || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(pilotId)) {
      throw new Error('Identificador do piloto inválido.');
    }
    return { modo: 'piloto_sites', limite: String(limit), pilot_id: pilotId.toLowerCase(), resumo: `Comparação de ${limit} sites` };
  }
  const segmentos = Array.isArray(body.segmentos) ? [...new Set(body.segmentos)] : [];
  const profundidade = Number(body.profundidade);
  if (!segmentos.length || segmentos.some(x => typeof x !== 'string' || !Object.hasOwn(TERMS, x))) throw new Error('Escolha pelo menos um segmento válido.');
  if (!Number.isInteger(profundidade) || profundidade < 1 || profundidade > 10) throw new Error('A profundidade deve estar entre 1 e 10.');
  if (body.cobertura === 'estadual') {
    const uf = typeof body.uf === 'string' ? body.uf.trim().toUpperCase() : '';
    if (uf.length !== 2 || !CAPITAIS.some(local => local.endsWith(`, ${uf}`)) || profundidade > 3) {
      throw new Error('Informe uma UF válida e profundidade de 1 a 3 para a busca ampliada.');
    }
    return { modo: 'estadual', uf, segmentos: segmentos.join(','), profundidade: String(profundidade),
      enriquecer_sites: String(body.enriquecerSites === true) };
  }
  const locais = typeof body.locais === 'string' ? body.locais.split(/\r?\n/).map(x => x.trim()).filter(Boolean) : [];
  if (!locais.length || locais.length > 20 || locais.some(x => x.length > 100 || /[\x00-\x1f]|#!#/.test(x))) throw new Error('Informe de 1 a 20 locais válidos, um por linha.');
  if (locais.length * segmentos.reduce((sum, x) => sum + TERMS[x], 0) > 20) throw new Error('Esta coleta excede 20 buscas. Reduza os locais ou segmentos.');
  const unicos = [...new Set(locais)];
  const opcaoEnriquecimento = body.enriquecerSites ?? body.enriquecer_sites;
  const enriquecerSites = opcaoEnriquecimento == null || opcaoEnriquecimento === true || opcaoEnriquecimento === 'true';
  return {
    locais: unicos.join('\n'), segmentos: segmentos.join(','), profundidade: String(profundidade),
    emails: body.emails === true || body.emails === 'true' ? 'true' : 'false',
    enriquecer_sites: String(enriquecerSites), modo: 'avulsa', resumo: unicos.join(' · ').slice(0, 180),
  };
}

async function authorized(req) {
  const match = /^Bearer ([^\s]+)$/.exec(header(req, 'authorization'));
  if (!match) return false;
  const response = await fetch(`${SUPABASE_URL}/auth/v1/user`, {
    redirect: 'error', headers: { apikey: PUBLISHABLE_KEY, Authorization: `Bearer ${match[1]}` }, signal: AbortSignal.timeout(10000),
  });
  if (!response.ok) return false;
  const user = await response.json();
  return user.id === AUTHORIZED_USER_ID;
}

function configRender() {
  const base = (process.env.RENDER_COLLECTOR_URL || '').trim().replace(/\/+$/, '');
  const token = process.env.RENDER_COLLECTOR_TOKEN || '';
  let parsed;
  try { parsed = new URL(base); } catch { parsed = null; }
  if (base !== COLLECTOR_URL || !parsed || parsed.protocol !== 'https:' || parsed.username || parsed.password || parsed.search || parsed.hash) {
    throw new Error('RENDER_COLLECTOR_URL deve apontar exclusivamente para o coletor PharmaLeads.');
  }
  if (!token) throw new Error('Configure RENDER_COLLECTOR_TOKEN na Vercel.');
  return { base, token, apiKey: process.env.RENDER_API_KEY?.trim() || '' };
}

async function renderRequest(path, method = 'GET', body) {
  const { base, token, apiKey } = configRender();
  if (path === 'start' && process.env.VERCEL_ENV === 'production' && !apiKey) {
    return {
      status: 503,
      payload: { error: 'Configure RENDER_API_KEY na Vercel para executar em One-Off Jobs de 2 GB.' },
    };
  }
  const endpoint = apiKey ? `/v1/jobs/${path}` : `/v1/${path}`;
  const unavailable = {
    status: 503,
    payload: { error: 'O coletor no Render está indisponível ou iniciando.' },
  };
  let response;
  let payload;
  try {
    response = await fetch(`${base}${endpoint}`, {
      method,
      headers: {
        Authorization: `Bearer ${token}`,
        ...(apiKey ? { 'X-Render-Api-Key': apiKey } : {}),
        ...(body ? { 'Content-Type': 'application/json' } : {}),
      },
      body: body ? JSON.stringify(body) : undefined,
      cache: 'no-store',
      redirect: 'error',
      signal: AbortSignal.timeout(30000),
    });
    payload = await response.json().catch(() => null);
  } catch {
    return unavailable;
  }
  if (apiKey && response.status === 404) {
    return { status: 503, payload: { error: 'Aguarde o deploy da versão com One-Off Jobs no Render.' } };
  }
  if (response.status === 401) {
    return { status: 502, payload: { error: 'O Render recusou a autenticação do coletor. Confira RENDER_COLLECTOR_TOKEN.' } };
  }
  if (!payload || typeof payload !== 'object') return unavailable;
  if (response.status >= 200 && response.status < 300 && !Object.hasOwn(payload, 'run')) return unavailable;
  return { status: response.status, payload };
}

export default async function handler(req, res) {
  res.setHeader?.('Cache-Control', 'no-store');
  try {
    const origin = header(req, 'origin');
    const localDevelopment = process.env.VERCEL_ENV === 'development'
      && /^http:\/\/(?:localhost|127\.0\.0\.1)(?::\d+)?$/.test(origin);
    if (origin && origin !== 'https://pharmaleads.vercel.app' && !localDevelopment) {
      return respond(res, 403, { error: 'Origem não permitida.' });
    }
    if (req.method !== 'GET' && req.method !== 'POST') return respond(res, 405, { error: 'Método não permitido.' });
    if (!await authorized(req)) return respond(res, 401, { error: 'Entre com o usuário autorizado no Supabase.' });
    if (req.method === 'GET') {
      const upstream = await renderRequest('status');
      return respond(res, upstream.status, upstream.payload);
    }
    const body = typeof req.body === 'string' ? JSON.parse(req.body) : req.body;
    if (JSON.stringify(body || {}).length > 10000) return respond(res, 413, { error: 'Configuração muito grande.' });
    if (body?.action === 'start') {
      let input;
      try { input = body.cobertura === 'nacional' ? entradaNacional(body, TERMS) : validateInput(body); }
      catch (error) { return respond(res, 400, { error: error.message }); }
      const upstream = await renderRequest('start', 'POST', { ...input, request_id: crypto.randomUUID() });
      return respond(res, upstream.status, upstream.payload);
    }
    if (body?.action === 'stop') {
      const upstream = await renderRequest('stop', 'POST', {});
      return respond(res, upstream.status, upstream.payload);
    }
    return respond(res, 400, { error: 'Ação inválida.' });
  } catch (error) {
    return respond(res, 502, { error: error instanceof Error ? error.message : 'Serviço de coleta indisponível.' });
  }
}
