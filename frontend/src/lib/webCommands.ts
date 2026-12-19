const sites = new Map(Object.entries({
  youtube:"www.youtube.com", gmail:"mail.google.com", "google maps":"maps.google.com",
  google:"www.google.com", github:"github.com", instagram:"www.instagram.com",
  whatsapp:"web.whatsapp.com", "whatsapp beta":"web.whatsapp.com", discord:"discord.com/app",
  spotify:"open.spotify.com", reddit:"www.reddit.com", x:"x.com", twitter:"x.com",
  linkedin:"www.linkedin.com", chatgpt:"chatgpt.com", netflix:"www.netflix.com",
  "google drive":"drive.google.com", "google docs":"docs.google.com", facebook:"www.facebook.com",
  "vs code":"vscode.dev", teams:"teams.microsoft.com", outlook:"outlook.live.com", wikipedia:"www.wikipedia.org",
  "my github repositories":"github.com/repos", "my github repos":"github.com/repos",
}));
export function webAction(input: string) {
  const text = input.trim().replace(/^(?:(?:hey )?skydive[, ]+)?(?:(?:can|could|would) you )?(?:please )?/i,"").replace(/[.!?]$/, "");
  const name = text.toLowerCase().replace(/^(open|go to|launch|visit|start) /,"").replace(/\bgit hub\b/,"github").replace(/^you tube$/,"youtube");
  const host = sites.get(name);
  if (host) return {url:"https://" + host, reply:"Open " + name + " in a new tab."};
  const search = /^(?:open (?:microsoft edge|chrome) and )?(?:search|find|look up)(?: (?:on )?(youtube|google|github|google maps))?(?: for)? (.+?)(?: on (youtube|google maps|google|github))?$/i.exec(text);
  if (search) {
    const engine = (search[1] || search[3] || "Google").toLowerCase();
    const base = engine === "youtube" ? "https://www.youtube.com/results?search_query=" :
      engine === "github" ? "https://github.com/search?q=" :
      engine === "google maps" ? "https://www.google.com/maps/search/?api=1&query=" : "https://www.google.com/search?q=";
    return {url:base + encodeURIComponent(search[2]), reply:"Search " + engine + " for “" + search[2] + "” in a new tab."};
  }
  if (/^(?:what(?:'s| is) (?:the )?)?(?:time|date)(?: is it| today)?$/i.test(text)) return {reply:new Date().toLocaleString()};
  const math = /^(?:(?:calculate|what is) )?(-?\d+(?:\.\d+)?)\s*([+*/x×-])\s*(-?\d+(?:\.\d+)?)$/i.exec(text);
  if (math) {
    const a=Number(math[1]), b=Number(math[3]), op=math[2];
    const result=op==="+"?a+b:op==="-"?a-b:op==="/"?a/b:a*b;
    return {reply:Number.isFinite(result)?String(Number(result.toPrecision(12))):"I can’t calculate that value."};
  }
  if (/^(hello|hey|hi|help|what can you do)$/i.test(text))
    return {reply:"Try “Open Gmail”, “Search YouTube for jazz” or “Calculate 256 × 16”. Connect your PC for Windows commands."};
  if (/^(show |open )?app packs$/i.test(text)) return {packs:true, reply:"Browse commands in App Packs."};
  if (/^(open|run|close|play|switch|show|scroll|click|take|mute|toggle|reopen|call|message|send|next|previous|turn|maximize|launch|start)\b/i.test(text))
    return {desktop:true,reply:"This needs the Windows app. Connect your PC, then review and run the command."};
  return {reply:"I didn’t recognize that. Try “Search Google for …” or open Help for examples."};
}
