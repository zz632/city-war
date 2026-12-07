// 城池战争 · Cloudflare Worker 反向代理
// 目标：将 ht.xn--0iv.gay（是.gay 子域）的所有请求反代到 HF Space
// 支持：HTTP / Socket.IO（WebSocket 透传）/ 表单与文件上传
// 部署：CF Dashboard → Workers & Pages → Create Worker → 粘贴本文件 → Deploy
//       → Settings → Domains & Routes → Add Custom Domain: ht.xn--0iv.gay

const TARGET = "zz632-city-war.hf.space"; // HF Space 原始地址（不含协议）

export default {
  async fetch(request) {
    const url = new URL(request.url);
    const origHost = url.hostname;          // 玩家访问的域名（ht.xn--0iv.gay）
    url.hostname = TARGET;                  // 回源到 HF Space（协议/端口/路径不变）

    const headers = new Headers(request.headers);
    headers.set("X-Forwarded-Host", origHost);
    headers.set("X-Forwarded-Proto", "https");
    // 让 Flask 看到的 Host 是我们的域名：重定向/生成的 URL 不会跳回 hf.space
    try { headers.set("Host", origHost); } catch (e) {}

    // WebSocket（Socket.IO websocket 传输）透传
    if (request.headers.get("Upgrade") === "websocket") {
      return fetch(new Request(url, request));
    }
    return fetch(new Request(url, { method: request.method, headers, body: request.body,
                                    redirect: "manual" }));
  }
};
