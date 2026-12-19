import browsers from "../../../app_packs/chrome-edge.json";
import chat from "../../../app_packs/discord-slack.json";
import notes from "../../../app_packs/obsidian.json";
import media from "../../../app_packs/spotify-media.json";
import code from "../../../app_packs/vscode-ide.json";
import messages from "../../../app_packs/whatsapp-beta.json";
import video from "../../../app_packs/youtube-video.json";

// Only ship the seven public integrations, never a user's custom pack files.
export const builtins = [browsers, chat, notes, media, code, messages, video];
