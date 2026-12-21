const sites = new Map(Object.entries({
  youtube:"www.youtube.com", "youtube music":"music.youtube.com", "youtube studio":"studio.youtube.com",
  gmail:"mail.google.com", "google maps":"maps.google.com", "google translate":"translate.google.com",
  "google calendar":"calendar.google.com", "google meet":"meet.google.com", "google sheets":"sheets.google.com",
  "google photos":"photos.google.com", "google news":"news.google.com", "google colab":"colab.research.google.com",
  google:"www.google.com", github:"github.com", gitlab:"gitlab.com", instagram:"www.instagram.com",
  whatsapp:"web.whatsapp.com", "whatsapp beta":"web.whatsapp.com", discord:"discord.com/app",
  spotify:"open.spotify.com", reddit:"www.reddit.com", x:"x.com", twitter:"x.com",
  linkedin:"www.linkedin.com", chatgpt:"chatgpt.com", claude:"claude.ai", gemini:"gemini.google.com",
  perplexity:"www.perplexity.ai", deepseek:"chat.deepseek.com", netflix:"www.netflix.com",
  "google drive":"drive.google.com", "google docs":"docs.google.com", facebook:"www.facebook.com",
  "vs code":"vscode.dev", teams:"teams.microsoft.com", outlook:"outlook.live.com",
  wikipedia:"www.wikipedia.org", notion:"www.notion.so", figma:"www.figma.com", canva:"www.canva.com",
  stackoverflow:"stackoverflow.com", "stack overflow":"stackoverflow.com",
  amazon:"www.amazon.in", flipkart:"www.flipkart.com", huggingface:"huggingface.co", vercel:"vercel.com",
  "physics wallah":"www.pw.live", physicswallah:"www.pw.live", pw:"www.pw.live", pwlive:"www.pw.live",
  unacademy:"unacademy.com", vedantu:"www.vedantu.com", byjus:"byjus.com",
  geeksforgeeks:"www.geeksforgeeks.org", gfg:"www.geeksforgeeks.org", leetcode:"leetcode.com",
  hackerrank:"www.hackerrank.com", codechef:"www.codechef.com", codeforces:"codeforces.com",
  kaggle:"www.kaggle.com", coursera:"www.coursera.org", udemy:"www.udemy.com",
  hotstar:"www.hotstar.com", jiocinema:"www.jiocinema.com", "prime video":"www.primevideo.com",
  swiggy:"www.swiggy.com", zomato:"www.zomato.com", irctc:"www.irctc.co.in",
  internshala:"internshala.com", nptel:"nptel.ac.in", swayam:"swayam.gov.in",
  zerodha:"zerodha.com", kite:"kite.zerodha.com", groww:"groww.in",
  myntra:"www.myntra.com", meesho:"www.meesho.com", ajio:"www.ajio.com",
  linear:"linear.app", excalidraw:"excalidraw.com", codepen:"codepen.io",
  supabase:"supabase.com", cloudflare:"www.cloudflare.com", railway:"railway.app",
  render:"render.com", netlify:"www.netlify.com", replit:"replit.com",
  overleaf:"www.overleaf.com", arxiv:"arxiv.org", "google scholar":"scholar.google.com",
  duolingo:"www.duolingo.com", "khan academy":"www.khanacademy.org", crunchyroll:"www.crunchyroll.com",
  chess:"www.chess.com", lichess:"lichess.org", cricbuzz:"www.cricbuzz.com",
  espncricinfo:"www.espncricinfo.com", imdb:"www.imdb.com", tradingview:"www.tradingview.com",
  substack:"substack.com", "hacker news":"news.ycombinator.com", "product hunt":"www.producthunt.com",
  "my github repositories":"github.com/repos", "my github repos":"github.com/repos",
}));

const KNOWN_BRAND_TLDS = [
  "github.com", "google.com", "youtube.com", "microsoft.com", "apple.com",
  "amazon.com", "amazon.in", "paypal.com", "facebook.com", "instagram.com",
  "whatsapp.com", "linkedin.com", "openai.com", "chatgpt.com", "claude.ai",
  "x.com", "twitter.com", "reddit.com", "netflix.com",
];

function isLookalikeHost(hostname: string): boolean {
  const h = hostname.trim().toLowerCase().replace(/\.$/, "");
  if (!h) return false;
  return KNOWN_BRAND_TLDS.some((b) => h !== b && !h.endsWith("." + b) && h.includes(b + "."));
}

const searchBases: Record<string, string> = {
  youtube: "https://www.youtube.com/results?search_query=",
  github: "https://github.com/search?type=repositories&q=",
  "google maps": "https://www.google.com/maps/search/?api=1&query=",
  google: "https://www.google.com/search?q=",
  reddit: "https://www.reddit.com/search/?q=",
  stackoverflow: "https://stackoverflow.com/search?q=",
  "stack overflow": "https://stackoverflow.com/search?q=",
  wikipedia: "https://en.wikipedia.org/w/index.php?search=",
  amazon: "https://www.amazon.in/s?k=",
  bing: "https://www.bing.com/search?q=",
  duckduckgo: "https://duckduckgo.com/?q=",
};

export function webAction(input: string) {
  const text = input
    .trim()
    .replace(/^(?:(?:hey )?skydive[, ]+)?(?:(?:can|could|would) you )?(?:please )?/i, "")
    .replace(/[.!?]$/, "");
  const name = text
    .toLowerCase()
    .replace(/^(open|go to|launch|visit|start) /, "")
    .replace(/^(?:dp|db|dd|di|uh|um|er|ah)\s+/i, "")
    .replace(/\bgit hub\b/, "github")
    .replace(/\byou tube\b/, "youtube")
    .replace(/\s+(?:website|site|web)$/i, "")
    .trim();
  const host = sites.get(name);
  if (host) return { url: "https://" + host, reply: "Open " + name + " in a new tab." };

  // Universal direct domain / HTTPS URL support (e.g. "open linear.app", "open pw.live", "visit example.org")
  const navMatch = /^(?:open|go to|launch|visit|navigate to|take me to)\s+(.+)$/i.exec(text);
  if (navMatch) {
    const rawDest = navMatch[1].trim().replace(/\s+(?:website|site|web|homepage)$/i, "").replace(/ dot /gi, ".").trim();
    if (/^https?:\/\/[^\s"\\]+$/i.test(rawDest)) {
      try {
        const parsed = new URL(rawDest);
        if ((parsed.protocol === "https:" || parsed.protocol === "http:") && !parsed.username && !isLookalikeHost(parsed.hostname)) {
          return { url: rawDest, reply: "Open " + parsed.hostname + " in a new tab." };
        }
      } catch { /* fall through */ }
    } else if (
      /^(?:[a-z0-9-]+\.)+[a-z]{2,}(?::\d+)?(?:[/?#][^\s"\\]*)?$/i.test(rawDest) &&
      !/\.(?:exe|bat|cmd|ps1|pdf|docx?|xlsx?|txt|py|js|png|jpe?g|zip)$/i.test(rawDest)
    ) {
      try {
        const parsed = new URL("https://" + rawDest);
        if (!isLookalikeHost(parsed.hostname)) {
          return { url: "https://" + rawDest, reply: "Open " + parsed.hostname + " in a new tab." };
        }
      } catch { /* fall through */ }
    }
    // Universal fallback for explicit website/visit commands: open Google Search so EVERY site is reachable!
    const isExplicitWeb = /^(?:visit|go to|navigate to|take me to)\s+/i.test(text) || /\b(?:website|site|homepage)\s*$/i.test(navMatch[1]);
    const safeQuery = rawDest;
    if (
      isExplicitWeb &&
      safeQuery.length >= 2 &&
      safeQuery.length <= 48 &&
      !/^(?:javascript|data|file|ftp|shell):/i.test(safeQuery) &&
      !/\band\b|\bsettings\b|\bnotepad\b|\bcalculator\b|\bwhatsapp\b|\bdownloads\b/i.test(safeQuery) &&
      !isLookalikeHost(safeQuery)
    ) {
      return {
        url: "https://www.google.com/search?q=" + encodeURIComponent(safeQuery),
        reply: "Search Google for “" + safeQuery + "” to open the official site.",
      };
    }
  }

  const engineNames = "youtube|google maps|google|github|reddit|stack ?overflow|wikipedia|amazon|bing|duckduckgo";
  const search = new RegExp(
    `^(?:open (?:microsoft edge|chrome|edge) and )?(?:search|find|look up)(?: (?:on |in )?(${engineNames}))?(?: for)? (.+?)(?: (?:on|in) (${engineNames}))?$`,
    "i",
  ).exec(text);
  if (search) {
    const rawEngine = (search[1] || search[3] || "google").toLowerCase().replace("stackoverflow", "stackoverflow");
    const engine = rawEngine === "stack overflow" ? "stack overflow" : rawEngine;
    const base = searchBases[engine] || searchBases.google;
    return {
      url: base + encodeURIComponent(search[2].trim()),
      reply: "Search " + engine + " for “" + search[2].trim() + "” in a new tab.",
    };
  }
  if (/^(?:what(?:'s| is) (?:the )?)?(?:time|date)(?: is it| today)?$/i.test(text))
    return { reply: new Date().toLocaleString() };
  if (/\b(?:post|publish|share)\b/i.test(text) && /\b(?:reddit|instagram|insta|twitter|linkedin|facebook|threads|bluesky|youtube|social)\b/i.test(text) || /\btweet\b/i.test(text)) {
    const clean = text.replace(/^(?:post|publish|share|tweet)\s+(?:to|on|in)?\s*(?:reddit|instagram|insta|twitter|x|linkedin|facebook|threads|bluesky|youtube|and|,|\s)+/i, "").replace(/^(?:about|saying)\s+/i, "").trim();
    if (/\b(?:twitter|tweet|x)\b/i.test(text) && !/\breddit|instagram|linkedin\b/i.test(text)) {
      return { url: "https://x.com/intent/tweet?text=" + encodeURIComponent(clean.slice(0, 280)), reply: "Open X composer with your draft in a new tab." };
    }
    if (/\breddit\b/i.test(text) && !/\btwitter|instagram|linkedin\b/i.test(text)) {
      return { url: "https://www.reddit.com/submit?title=" + encodeURIComponent(clean.slice(0, 120)) + "&text=" + encodeURIComponent(clean), reply: "Open Reddit composer with your draft in a new tab." };
    }
    return { desktop: true, social: true, reply: "Open Social Studio (connect PC to auto-attach local photos/videos)." };
  }
  const math = /^(?:(?:calculate|what is|compute) )?(-?\d+(?:\.\d+)?)\s*([+*/x×÷-])\s*(-?\d+(?:\.\d+)?)$/i.exec(text);
  if (math) {
    const a = Number(math[1]), b = Number(math[3]), op = math[2];
    const result = op === "+" ? a + b : op === "-" ? a - b : op === "/" || op === "÷" ? a / b : a * b;
    return { reply: Number.isFinite(result) ? String(Number(result.toPrecision(12))) : "I can’t calculate that value." };
  }
  if (/^(hello|hey|hi|help|what can you do)$/i.test(text))
    return { reply: "Try “Open Gmail”, “Search YouTube for jazz”, “Search Reddit for Windows tips” or “Calculate 256 × 16”. Connect your PC for Windows commands." };
  if (/^(show |open )?app packs$/i.test(text)) return { packs: true, reply: "Browse commands in App Packs." };
  if (/^(open|run|close|play|switch|show|scroll|click|take|mute|toggle|reopen|call|message|send|next|previous|turn|maximize|minimize|launch|start)\b/i.test(text))
    return { desktop: true, reply: "This needs the Windows app. Connect your PC, then review and run the command." };
  return { reply: "I didn’t recognize that. Try “Search Google for …” or open Help for examples." };
}
