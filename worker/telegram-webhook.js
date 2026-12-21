// Cloudflare Worker (ফ্রি): Telegram এর মেসেজ পেয়ে GitHub কে জানায়, তাতে .github/workflows/telegram.yml চলে।
// Worker এর Settings → Variables এ বসাতে হবে (Secret হিসেবে):
//   TG_SECRET    : আপনার বানানো যেকোনো গোপন শব্দ (webhook সেট করার সময় একই শব্দ দেবেন)
//   GH_TOKEN     : GitHub fine-grained token (শুধু এই রিপো, Contents: Read and write)
//   GH_REPO      : forhadfh90-crypto/Ai-Facebook-page-automation-   (বানানটা হুবহু রিপোর মতো)
//   TG_OWNER_ID  : (ঐচ্ছিক, আইডি জানার পর) আপনার Telegram আইডি; অন্যের মেসেজ GitHub পর্যন্ত যাবে না
export default {
  async fetch(request, env) {
    if (request.method !== "POST") return new Response("ok");
    if (request.headers.get("X-Telegram-Bot-Api-Secret-Token") !== env.TG_SECRET) {
      return new Response("forbidden", { status: 403 });
    }
    let update;
    try { update = await request.json(); } catch (e) { return new Response("ok"); }
    const msg = update.message || update.edited_message;
    if (!msg) return new Response("ok");
    if (env.TG_OWNER_ID && String(msg.from && msg.from.id) !== String(env.TG_OWNER_ID)) {
      return new Response("ok");
    }
    const r = await fetch(`https://api.github.com/repos/${env.GH_REPO}/dispatches`, {
      method: "POST",
      headers: {
        "Authorization": `Bearer ${env.GH_TOKEN}`,
        "Accept": "application/vnd.github+json",
        "User-Agent": "telegram-webhook-worker",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ event_type: "telegram", client_payload: { update } }),
    });
    // সবসময় 200 ফেরত দিই, নইলে Telegram একই মেসেজ বারবার পাঠাবে
    return new Response(r.status === 204 ? "ok" : `github ${r.status}`);
  },
};
