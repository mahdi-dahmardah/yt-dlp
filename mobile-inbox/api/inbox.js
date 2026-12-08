import { createHash, timingSafeEqual } from 'node:crypto';

const inboxKey = 'yt-dlp:mobile-inbox:v1:pending';
const titlesKey = `${inboxKey}:titles`;
const activeKey = `${inboxKey}:active`;
const pendingUrlsKey = `${inboxKey}:urls`;
const indexedKey = `${pendingUrlsKey}:initialized`;
const requestIdPattern = /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;
const videoIdPattern = /^[A-Za-z0-9_-]{11}$/;

const enqueue = `
  if redis.call('EXISTS', KEYS[5]) == 0 then
    for _, member in ipairs(redis.call('ZRANGE', KEYS[1], 0, -1)) do
      redis.call('HSETNX', KEYS[2], cjson.decode(member).url, member)
    end
    redis.call('SET', KEYS[5], '1')
  end
  local queued = redis.call('HGET', KEYS[2], ARGV[1])
  if queued == ARGV[2] then return 0 end
  if queued or redis.call('SISMEMBER', KEYS[4], ARGV[5]) == 1 then return -1 end
  redis.call('ZADD', KEYS[1], ARGV[3], ARGV[2])
  redis.call('HSET', KEYS[2], ARGV[1], ARGV[2])
  if ARGV[4] ~= '' then redis.call('HSET', KEYS[3], ARGV[2], ARGV[4]) end
  return 1`;

const acknowledge = `
  local removed = redis.call('ZREM', KEYS[1], ARGV[2])
  if removed == 0 then return 0 end
  if redis.call('HGET', KEYS[2], ARGV[1]) == ARGV[2] then
    redis.call('HDEL', KEYS[2], ARGV[1])
  end
  redis.call('HDEL', KEYS[3], ARGV[2])
  if ARGV[3] ~= '' then redis.call('SADD', KEYS[4], ARGV[3]) end
  return 1`;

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

function videoUrl(value) {
  const url = new URL(value);
  let id;
  if (url.hostname === 'youtu.be') {
    id = url.pathname.replace(/^\/+|\/+$/g, '');
  } else if (['youtube.com', 'www.youtube.com', 'm.youtube.com', 'music.youtube.com'].includes(url.hostname)) {
    id = url.pathname === '/watch' ? url.searchParams.get('v') : url.pathname.match(/^\/(?:shorts|live)\/([^/]+)/)?.[1];
  }
  return videoIdPattern.test(id ?? '') ? `https://www.youtube.com/watch?v=${id}` : '';
}

function digest(url) {
  return createHash('sha256').update(url).digest('hex');
}

async function readItems() {
  const entries = await redis(['ZRANGE', inboxKey, 0, 99, 'WITHSCORES']);
  if (!entries.length) return [];
  const members = entries.filter((_, index) => index % 2 === 0);
  const titles = await redis(['HMGET', titlesKey, ...members]);
  return members.map((member, index) => ({
    ...JSON.parse(member), receivedAt: Number(entries[index * 2 + 1]), ...(titles[index] && { title: titles[index] }),
  }));
}

async function redis(command, transaction = false) {
  const url = process.env.UPSTASH_REDIS_REST_URL || process.env.KV_REST_API_URL;
  const token = process.env.UPSTASH_REDIS_REST_TOKEN || process.env.KV_REST_API_TOKEN;
  if (!url || !token) {
    throw new Error('Redis credentials are missing');
  }

  const response = await fetch(transaction ? new URL('/multi-exec', url) : url, {
    method: 'POST',
    headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
    body: JSON.stringify(command),
    signal: AbortSignal.timeout(5000),
  });
  if (!response.ok) {
    throw new Error(`Redis returned HTTP ${response.status}`);
  }
  const data = await response.json();
  const replies = transaction ? data : [data];
  const results = replies.map(({ result, error }) => {
    if (error || result === undefined) throw new Error('Redis did not complete the command');
    return result;
  });
  return transaction ? results : results[0];
}

export default {
  async fetch(request) {
    const { method } = request;
    if (!['GET', 'POST', 'PUT', 'DELETE'].includes(method)) {
      return reply({ error: 'Method not allowed' }, 405, { Allow: 'GET, POST, PUT, DELETE' });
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
        return reply({ items: await readItems() });
      }

      const body = await request.json().catch(() => null);
      if (method === 'PUT') {
        const active = body?.active;
        if (!Array.isArray(active) || !active.every(value => typeof value === 'string' && /^[0-9a-f]{64}$/.test(value))) {
          return reply({ error: 'A list of active video hashes is required' }, 400);
        }
        const update = [['DEL', activeKey]];
        for (let index = 0; index < active.length; index += 500) {
          update.push(['SADD', activeKey, ...active.slice(index, index + 500)]);
        }
        await redis(update, true);
        return reply({ items: await readItems() });
      }
      const item = parseItem(body);
      if (!item) {
        return reply({ error: 'A request UUID and an HTTP or HTTPS URL are required' }, 400);
      }

      const video = videoUrl(item.url);
      if (method === 'POST') {
        item.url = video || item.url;
        const member = JSON.stringify(item);
        const title = typeof body.title === 'string' ? body.title.trim().slice(0, 512).trimEnd() : '';
        const added = await redis(['EVAL', enqueue, 5, inboxKey, pendingUrlsKey, titlesKey, activeKey, indexedKey,
          item.url, member, Date.now(), title, video ? digest(video) : '']);
        if (added === -1) return reply({ duplicate: true }, 409);
        return reply({ item }, added ? 201 : 200);
      }

      await redis(['EVAL', acknowledge, 4, inboxKey, pendingUrlsKey, titlesKey, activeKey,
        item.url, JSON.stringify(item), body.active === true && video ? digest(video) : '']);
      return reply({ item });
    } catch (error) {
      console.error('Mobile inbox request failed:', error.message);
      return reply({ error: 'Inbox is temporarily unavailable' }, 503);
    }
  },
};
