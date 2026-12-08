import { timingSafeEqual } from 'node:crypto';

const inboxKey = 'yt-dlp:mobile-inbox:v1:pending';
const requestIdPattern = /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;

function reply(body, status = 200, headers = {}) {
  return Response.json(body, {
    status,
    headers: { 'Cache-Control': 'no-store', ...headers },
  });
}

function authorized(request, token) {
  const actual = Buffer.from(request.headers.get('Authorization') ?? '');
  const expected = Buffer.from(`Bearer ${token}`);
  return actual.length === expected.length && timingSafeEqual(actual, expected);
}

function parseItem(body) {
  if (typeof body?.id !== 'string' || body.id.length !== 36 || !requestIdPattern.test(body.id)
      || typeof body.url !== 'string' || body.url.length > 4096) {
    return null;
  }

  const url = URL.parse(body.url);
  if (!url || !['http:', 'https:'].includes(url.protocol) || url.username || url.password
      || url.href.length > 4096) {
    return null;
  }

  return { id: body.id, url: url.href };
}

async function redis(command) {
  const url = process.env.UPSTASH_REDIS_REST_URL || process.env.KV_REST_API_URL;
  const token = process.env.UPSTASH_REDIS_REST_TOKEN || process.env.KV_REST_API_TOKEN;
  if (!url || !token) {
    throw new Error('Redis credentials are missing');
  }

  const response = await fetch(url, {
    method: 'POST',
    headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
    body: JSON.stringify(command),
    signal: AbortSignal.timeout(5000),
  });
  if (!response.ok) {
    throw new Error(`Redis returned HTTP ${response.status}`);
  }
  const { result, error } = await response.json();
  if (error || result === undefined) {
    throw new Error('Redis did not complete the command');
  }
  return result;
}

export default {
  async fetch(request) {
    const { method } = request;
    if (!['GET', 'POST', 'DELETE'].includes(method)) {
      return reply({ error: 'Method not allowed' }, 405, { Allow: 'GET, POST, DELETE' });
    }

    const token = method === 'POST' ? process.env.INBOX_SEND_TOKEN : process.env.INBOX_SYNC_TOKEN;
    if (!token) {
      return reply({ error: 'Inbox is not configured' }, 503);
    }
    if (!authorized(request, token)) {
      return reply({ error: 'Unauthorized' }, 401);
    }

    try {
      if (method === 'GET') {
        const entries = await redis(['ZRANGE', inboxKey, 0, 99, 'WITHSCORES']);
        const items = [];
        for (let index = 0; index < entries.length; index += 2) {
          items.push({ ...JSON.parse(entries[index]), receivedAt: Number(entries[index + 1]) });
        }
        return reply({ items });
      }

      const item = parseItem(await request.json().catch(() => null));
      if (!item) {
        return reply({ error: 'A request UUID and an HTTP or HTTPS URL are required' }, 400);
      }

      const member = JSON.stringify(item);
      if (method === 'POST') {
        const added = await redis(['ZADD', inboxKey, 'NX', Date.now(), member]);
        return reply({ item }, added ? 201 : 200);
      }

      await redis(['ZREM', inboxKey, member]);
      return reply({ item });
    } catch (error) {
      console.error('Mobile inbox request failed:', error.message);
      return reply({ error: 'Inbox is temporarily unavailable' }, 503);
    }
  },
};
