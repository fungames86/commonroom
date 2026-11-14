// Messages go through this Mac. Voice and video go computer to computer
// on the same Wi-Fi. Opening a game only happens from a click here.

const $ = (id) => document.getElementById(id);

const state = {
  info: null,
  me: null,
  code: "",
  members: [],
  channels: [],
  messages: {},
  dms: [],
  unread: {},
  active: "general",
  games: [],
  gameQuery: "",
  voiceRoom: "",
  muted: false,
  camera: false,
  stream: null,
  pcs: new Map(),
  remoteStreams: new Map(),
  ws: null,
  allowReconnect: true,
  ringMode: "",
  ringTimer: 0,
  askId: "",
  askGame: "",
  typingTimer: 0,
  tab: "chat",
};

function userId() {
  let id = localStorage.getItem("commonroom-user") || "";
  if (!/^[A-Za-z0-9_-]{8,64}$/.test(id)) {
    const raw = (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()));
    id = "u" + raw.replace(/-/g, "").slice(0, 20);
    localStorage.setItem("commonroom-user", id);
  }
  return id;
}

function toast(text) {
  const node = $("toast");
  node.textContent = text;
  node.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => {
    node.hidden = true;
  }, 3200);
}

function avatarColor(name) {
  let hash = 0;
  for (const ch of name || "?") hash = (hash * 33 + ch.charCodeAt(0)) >>> 0;
  return `hsl(${hash % 360} 42% 38%)`;
}

function initial(name) {
  const letter = (name || "?").trim().charAt(0).toUpperCase();
  return letter || "?";
}

function dayLabel(ts) {
  const date = new Date(ts);
  const today = new Date();
  if (date.toDateString() === today.toDateString()) return "Today";
  return date.toLocaleDateString([], { month: "short", day: "numeric" });
}

function clock(ts) {
  return new Date(ts).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

function topicFor(channel) {
  if (channel === "general") return "Chat with the people in this room.";
  if (channel === "games") return "Talk about games, or open one from the list.";
  if (channel === "ideas") return "Save ideas here.";
  if (channel === "hangout") return "Voice and video.";
  if (String(channel).startsWith("dm:")) return "Just the two of you.";
  if (String(channel).startsWith("call-")) return "A private call.";
  return "A room you made.";
}

function titleFor(channel) {
  if (channel === "hangout") return "Hangout";
  if (String(channel).startsWith("dm:")) {
    const id = channel.slice(3);
    const dm = state.dms.find((item) => item.userId === id);
    const member = state.members.find((item) => item.id === id);
    return (dm && dm.name) || (member && member.name) || "Message";
  }
  if (String(channel).startsWith("call-")) return "Call";
  const found = state.channels.find((item) => item.id === channel);
  return found ? found.name : channel;
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast("Copied.");
  } catch (err) {
    toast("Select the code and copy it.");
  }
}

function chime() {
  try {
    const ctx = chime.ctx || new AudioContext();
    chime.ctx = ctx;
    ctx.resume();
    const now = ctx.currentTime;
    const gain = ctx.createGain();
    gain.gain.setValueAtTime(0.0001, now);
    gain.gain.exponentialRampToValueAtTime(0.04, now + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.42);
    gain.connect(ctx.destination);
    const osc = ctx.createOscillator();
    osc.type = "sine";
    osc.frequency.setValueAtTime(523, now);
    osc.frequency.setValueAtTime(659, now + 0.16);
    osc.connect(gain);
    osc.start(now);
    osc.stop(now + 0.44);
  } catch (err) {
    // The banner is enough if sound is blocked.
  }
}

function send(payload) {
  if (!state.ws || state.ws.readyState !== WebSocket.OPEN) return;
  state.ws.send(JSON.stringify(payload));
}

function showGate(status) {
  $("splash").hidden = true;
  $("app").hidden = true;
  $("gate").hidden = false;
  const remote = !state.info || state.info.needsCode;
  $("code-field").hidden = !remote;
  $("local-share").hidden = remote;
  if (!remote) {
    $("code-value").textContent = state.info.code || "";
    $("share-url").textContent = state.info.url || "";
  }
  $("gate-status").textContent = status || "";
  $("name").focus();
}

function setTab(tab) {
  state.tab = tab;
  $("app").classList.remove("tab-rooms", "tab-chat", "tab-people");
  $("app").classList.add("tab-" + tab);
  $("rail-home").classList.toggle("active", tab !== "people");
  $("rail-games").classList.toggle("active", tab === "chat" && state.active === "games");
  $("rail-people").classList.toggle("active", tab === "people");
}

function setActive(channel) {
  state.active = channel;
  state.unread[channel] = 0;
  $("title").textContent = titleFor(channel);
  $("topic").textContent = topicFor(channel);
  const label = titleFor(channel);
  $("composer-text").placeholder = channel === "hangout" ? "" : "Message " + label;
  if (window.matchMedia("(max-width: 720px)").matches && state.tab === "rooms") {
    setTab("chat");
  }
  renderChannels();
  renderLayout();
  renderMessages(true);
}

function renderChannels() {
  const list = $("channel-list");
  list.replaceChildren();
  const ordered = [
    ...state.channels.filter((channel) => channel.kind !== "voice"),
    ...state.channels.filter((channel) => channel.kind === "voice"),
  ];
  for (const channel of ordered) {
    if (channel.kind === "voice") {
      const label = document.createElement("p");
      label.className = "col-label";
      label.textContent = "Voice";
      list.append(label);
    }
    const button = document.createElement("button");
    button.type = "button";
    button.className = "chan" + (channel.id === state.active ? " active" : "");
    const name = document.createElement("span");
    const mark = document.createElement("span");
    mark.className = "mark";
    mark.textContent = channel.kind === "voice" ? "●" : "#";
    name.append(mark, document.createTextNode(channel.name));
    button.append(name);
    const unread = state.unread[channel.id] || 0;
    if (unread) {
      const badge = document.createElement("span");
      badge.className = "badge";
      badge.textContent = String(unread);
      button.append(badge);
    }
    button.addEventListener("click", () => setActive(channel.id));
    list.append(button);
    if (channel.id === "hangout") {
      for (const member of state.members.filter((item) => item.voice === "hangout")) {
        const line = document.createElement("div");
        line.className = "voice-person";
        line.textContent = member.name + (member.muted ? " (muted)" : "");
        list.append(line);
      }
    }
  }
  for (const dm of state.dms) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "chan" + (state.active === dm.channel ? " active" : "");
    button.textContent = dm.name;
    if (state.unread[dm.channel]) {
      const badge = document.createElement("span");
      badge.className = "badge";
      badge.textContent = "!";
      button.append(badge);
    }
    button.addEventListener("click", () => openDm(dm.userId, dm.name));
    list.append(button);
  }
  if (state.voiceRoom.startsWith("call-")) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "chan" + (state.active === state.voiceRoom ? " active" : "");
    button.textContent = "Call";
    button.addEventListener("click", () => setActive(state.voiceRoom));
    list.append(button);
  }
}

function renderPeople() {
  const box = $("people");
  box.replaceChildren();
  const me = state.members.find((item) => state.me && item.id === state.me.id);
  if (me && me.activity) {
    $("activity-line").hidden = false;
    $("activity-text").textContent = me.activity;
  } else {
    $("activity-line").hidden = true;
  }
  if (!state.members.length) {
    const empty = document.createElement("p");
    empty.className = "empty";
    empty.textContent = "Just you for now. Share the code so someone can join.";
    box.append(empty);
    return;
  }
  for (const member of state.members) {
    const row = document.createElement("div");
    row.className = "person";
    const face = document.createElement("div");
    face.className = "letter";
    face.style.background = avatarColor(member.name);
    face.textContent = initial(member.name);
    const who = document.createElement("div");
    who.className = "who";
    const strong = document.createElement("strong");
    const mine = state.me && member.id === state.me.id;
    strong.textContent = member.name + (mine ? " (you)" : "");
    who.append(strong);
    const detail = member.activity || (member.voice ? "In a call" : "");
    if (detail) {
      const em = document.createElement("em");
      em.textContent = detail;
      who.append(em);
    }
    row.append(face, who);
    if (!mine) {
      const acts = document.createElement("div");
      acts.className = "acts";
      for (const [act, label] of [["dm", "Message"], ["call", "Call"], ["video", "Video"]]) {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = label;
        button.dataset.act = act;
        button.dataset.id = member.id;
        button.dataset.name = member.name;
        acts.append(button);
      }
      row.append(acts);
    }
    box.append(row);
  }
}

function renderGames() {
  const box = $("library");
  box.replaceChildren();
  const query = state.gameQuery.trim().toLowerCase();
  let lastGroup = "";
  const games = state.games.filter((game) => game.name.toLowerCase().includes(query));
  if (!games.length) {
    const empty = document.createElement("p");
    empty.className = "empty";
    empty.textContent = "No games matched.";
    box.append(empty);
    return;
  }
  for (const game of games) {
    if (game.group !== lastGroup) {
      lastGroup = game.group;
      const label = document.createElement("p");
      label.className = "group-label";
      label.textContent = game.group === "launchers" ? "Launchers" : "Your games";
      box.append(label);
    }
    const row = document.createElement("div");
    row.className = "game";
    const letter = document.createElement("div");
    letter.className = "letter";
    letter.style.background = avatarColor(game.name);
    letter.textContent = initial(game.name);
    const img = document.createElement("img");
    img.alt = "";
    img.hidden = true;
    img.addEventListener("load", () => {
      img.hidden = false;
      letter.hidden = true;
    });
    img.src = "/icon/" + game.id + ".png";
    const name = document.createElement("div");
    name.className = "game-name";
    const strong = document.createElement("strong");
    strong.textContent = game.name;
    name.append(strong);
    const acts = document.createElement("div");
    acts.className = "acts";
    const open = document.createElement("button");
    open.type = "button";
    open.dataset.act = "open";
    open.dataset.id = game.id;
    open.textContent = state.me && state.me.local ? "Open" : "Ask";
    const invite = document.createElement("button");
    invite.type = "button";
    invite.dataset.act = "invite";
    invite.dataset.id = game.id;
    invite.textContent = "Invite";
    acts.append(open, invite);
    row.append(letter, img, name, acts);
    box.append(row);
  }
}

function renderMessage(message, grouped) {
  if (message.kind === "system") {
    const line = document.createElement("p");
    line.className = "system";
    line.textContent = message.text;
    return line;
  }
  const row = document.createElement("article");
  row.className = "msg" + (grouped ? " grouped" : "");
  const face = document.createElement("div");
  face.className = "avatar";
  face.style.background = avatarColor(message.name);
  face.textContent = initial(message.name);
  const body = document.createElement("div");
  if (!grouped) {
    const meta = document.createElement("div");
    meta.className = "meta";
    const strong = document.createElement("strong");
    strong.textContent = message.name || "Commonroom";
    const time = document.createElement("time");
    time.dateTime = new Date(message.ts).toISOString();
    time.textContent = clock(message.ts);
    meta.append(strong, time);
    body.append(meta);
  }
  const text = document.createElement("p");
  text.className = "body";
  text.textContent = message.text;
  body.append(text);
  if (message.kind === "play" && message.gameId) {
    const card = document.createElement("div");
    card.className = "play-card";
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.game = message.gameId;
    button.textContent = state.me && state.me.local ? "Open" : "Ask to open";
    card.append(button);
    body.append(card);
  }
  row.append(face, body);
  return row;
}

function nearBottom(node) {
  return node.scrollHeight - node.scrollTop - node.clientHeight < 90;
}

function renderMessages(force) {
  const log = $("log");
  const stick = force || nearBottom(log);
  log.replaceChildren();
  const items = state.messages[state.active] || [];
  if (!items.length) {
    const empty = document.createElement("p");
    empty.className = "empty";
    empty.textContent = "This room is quiet. Say hello.";
    log.append(empty);
  }
  let lastDay = "";
  let previous = null;
  for (const message of items) {
    const day = dayLabel(message.ts || Date.now());
    if (day !== lastDay) {
      lastDay = day;
      const marker = document.createElement("div");
      marker.className = "day";
      marker.textContent = day;
      log.append(marker);
      previous = null;
    }
    const grouped = previous
      && previous.kind === "chat"
      && message.kind === "chat"
      && previous.userId === message.userId
      && message.ts - previous.ts < 120000;
    log.append(renderMessage(message, grouped));
    previous = message;
  }
  if (stick) log.scrollTop = log.scrollHeight;
}

function videoLive(stream) {
  const track = stream && stream.getVideoTracks()[0];
  return !!(track && track.readyState === "live" && track.enabled && !track.muted);
}

function renderLayout() {
  const voiceView = state.active === "hangout" || String(state.active).startsWith("call-");
  const inCall = !!state.voiceRoom;
  $("lobby").hidden = !(state.active === "hangout" && !inCall);
  $("log").hidden = voiceView;
  $("composer").hidden = voiceView;
  $("typing").hidden = voiceView;
  $("calldock").hidden = !inCall;
  $("calldock").classList.toggle("large", voiceView && inCall);
  const names = $("voice-names");
  names.replaceChildren();
  for (const member of state.members.filter((item) => item.voice === "hangout")) {
    const line = document.createElement("div");
    line.className = "voice-person";
    line.textContent = member.name + " is in Hangout";
    names.append(line);
  }
}

function renderCall() {
  renderLayout();
  const box = $("tiles");
  if (!state.voiceRoom || !state.me) {
    box.replaceChildren();
    return;
  }
  const people = [{
    id: state.me.id,
    name: state.me.name,
    muted: state.muted,
    video: state.camera,
    self: true,
  }];
  for (const member of state.members) {
    if (member.id !== state.me.id && member.voice === state.voiceRoom) {
      people.push({ ...member, self: false });
    }
  }
  const keep = new Set(people.map((person) => person.id));
  for (const child of [...box.children]) {
    if (!keep.has(child.dataset.id)) child.remove();
  }
  for (const person of people) {
    let tile = box.querySelector(`[data-id="${CSS.escape(person.id)}"]`);
    if (!tile) {
      tile = document.createElement("div");
      tile.className = "tile";
      tile.dataset.id = person.id;
      const video = document.createElement("video");
      video.autoplay = true;
      video.playsInline = true;
      if (person.self) video.muted = true;
      const face = document.createElement("div");
      face.className = "face";
      const label = document.createElement("div");
      label.className = "label";
      tile.append(video, face, label);
      box.append(tile);
    }
    const showVideo = person.self ? state.camera : !!person.video;
    tile.querySelector(".label").textContent = person.name + (person.muted ? " · muted" : "");
    const face = tile.querySelector(".face");
    face.textContent = initial(person.name);
    face.style.background = avatarColor(person.name);
    face.hidden = showVideo;
    const video = tile.querySelector("video");
    video.classList.toggle("on", showVideo);
    const stream = person.self ? state.stream : state.remoteStreams.get(person.id);
    if (stream && video.srcObject !== stream) {
      video.srcObject = stream;
      video.play().catch(() => {
        $("hear").hidden = false;
      });
    }
  }
  $("call-mute").textContent = state.muted ? "Unmute" : "Mute";
  $("call-mute").setAttribute("aria-pressed", state.muted ? "true" : "false");
  $("call-cam").textContent = state.camera ? "Camera off" : "Camera on";
  $("call-cam").setAttribute("aria-pressed", state.camera ? "true" : "false");
}

function renderAll() {
  renderChannels();
  renderPeople();
  renderGames();
  renderMessages(true);
  renderCall();
  $("invite-code").textContent = state.code || "";
  $("invite-url").textContent = (state.info && state.info.url) || "";
}

function rememberMessage(channel, message) {
  const list = state.messages[channel] || (state.messages[channel] = []);
  if (list.some((item) => item.id === message.id)) return;
  list.push(message);
  if (list.length > 300) list.splice(0, list.length - 300);
}

function cleanupMedia() {
  for (const pc of state.pcs.values()) pc.close();
  state.pcs.clear();
  state.remoteStreams.clear();
  if (state.stream) {
    for (const track of state.stream.getTracks()) track.stop();
  }
  state.stream = null;
  state.voiceRoom = "";
  state.muted = false;
  state.camera = false;
  $("hear").hidden = true;
  renderCall();
}

function leaveVoice() {
  if (state.voiceRoom) send({ type: "voice_leave" });
  const wasPrivate = state.voiceRoom.startsWith("call-");
  cleanupMedia();
  if (wasPrivate || state.active === "hangout") setActive("general");
  else renderChannels();
}

function mediaError(err) {
  const name = err && err.name;
  if (name === "NotAllowedError" || name === "SecurityError") {
    toast("Allow the microphone in System Settings, under Privacy & Security.");
  } else if (name === "NotFoundError") {
    toast("This Mac does not see a microphone.");
  } else {
    toast("The call could not start.");
  }
}

async function joinVoice(room, withVideo) {
  if (!room) return;
  if (state.voiceRoom && state.voiceRoom !== room) leaveVoice();
  if (state.voiceRoom === room && state.stream) {
    if (withVideo && !state.camera) await toggleCamera();
    setActive(room === "hangout" ? "hangout" : room);
    return;
  }
  try {
    state.stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true },
      video: withVideo ? { width: 640, height: 360 } : false,
    });
  } catch (err) {
    mediaError(err);
    return;
  }
  state.camera = withVideo;
  state.muted = false;
  state.voiceRoom = room;
  send({ type: "voice_join", room, video: withVideo });
  setActive(room === "hangout" ? "hangout" : room);
  renderCall();
}

async function toggleMute() {
  if (!state.stream) return;
  state.muted = !state.muted;
  for (const track of state.stream.getAudioTracks()) track.enabled = !state.muted;
  send({ type: "voice_flags", muted: state.muted, video: state.camera });
  renderCall();
}

async function toggleCamera() {
  if (!state.stream) return;
  if (state.camera) {
    for (const track of state.stream.getVideoTracks()) {
      track.stop();
      state.stream.removeTrack(track);
      for (const pc of state.pcs.values()) {
        const sender = pc.getSenders().find((item) => item.track === track);
        if (sender) pc.removeTrack(sender);
      }
    }
    state.camera = false;
  } else {
    try {
      const cam = await navigator.mediaDevices.getUserMedia({
        video: { width: 640, height: 360 },
        audio: false,
      });
      const track = cam.getVideoTracks()[0];
      state.stream.addTrack(track);
      for (const pc of state.pcs.values()) pc.addTrack(track, state.stream);
      state.camera = true;
    } catch (err) {
      mediaError(err);
      return;
    }
  }
  send({ type: "voice_flags", muted: state.muted, video: state.camera });
  renderCall();
}

function watchStream(peerId, stream) {
  state.remoteStreams.set(peerId, stream);
  for (const track of stream.getTracks()) {
    track.onmute = () => renderCall();
    track.onunmute = () => renderCall();
    track.onended = () => renderCall();
  }
  renderCall();
}

function ensurePeer(peerId, offer) {
  const existing = state.pcs.get(peerId);
  if (existing) return existing;
  const pc = new RTCPeerConnection({ iceServers: [] });
  pc.role = offer ? "offer" : "wait";
  pc.connectedOnce = !!offer;
  pc.makingOffer = false;
  pc.polite = state.me && state.me.id > peerId;
  state.pcs.set(peerId, pc);
  if (state.stream) {
    for (const track of state.stream.getTracks()) pc.addTrack(track, state.stream);
  }
  pc.onicecandidate = (event) => {
    if (event.candidate) {
      send({ type: "signal", to: peerId, data: { kind: "ice", candidate: event.candidate } });
    }
  };
  pc.ontrack = (event) => {
    const [stream] = event.streams;
    if (stream) watchStream(peerId, stream);
  };
  pc.onnegotiationneeded = async () => {
    if (pc.role === "wait" && !pc.connectedOnce) return;
    await sendOffer(pc, peerId);
  };
  return pc;
}

async function sendOffer(pc, peerId) {
  try {
    pc.makingOffer = true;
    await pc.setLocalDescription(await pc.createOffer());
    send({
      type: "signal",
      to: peerId,
      data: { kind: "description", description: pc.localDescription },
    });
  } catch (err) {
    toast("The call hit a snag. Leave and join again.");
  } finally {
    pc.makingOffer = false;
  }
}

async function flushIce(pc) {
  const queued = pc.iceQueue || [];
  pc.iceQueue = [];
  for (const candidate of queued) {
    try {
      await pc.addIceCandidate(candidate);
    } catch (err) {
      // A late candidate can be ignored.
    }
  }
}

async function onSignal(from, data) {
  if (!state.voiceRoom || !data) return;
  const offer = state.me && state.me.id < from;
  const pc = ensurePeer(from, offer);
  if (data.kind === "ice") {
    if (!pc.remoteDescription) {
      pc.iceQueue = pc.iceQueue || [];
      pc.iceQueue.push(data.candidate);
      return;
    }
    try {
      await pc.addIceCandidate(data.candidate);
    } catch (err) {
      // Ignore a candidate that arrives out of order.
    }
    return;
  }
  if (data.kind !== "description" || !data.description) return;
  const description = data.description;
  const collision = description.type === "offer" && (pc.makingOffer || pc.signalingState !== "stable");
  if (collision && !pc.polite) return;
  try {
    if (collision) await pc.setLocalDescription({ type: "rollback" });
    await pc.setRemoteDescription(description);
  } catch (err) {
    return;
  }
  if (description.type === "offer") {
    await pc.setLocalDescription(await pc.createAnswer());
    pc.connectedOnce = true;
    send({
      type: "signal",
      to: from,
      data: { kind: "description", description: pc.localDescription },
    });
  }
  await flushIce(pc);
}

function closePeer(peerId) {
  const pc = state.pcs.get(peerId);
  if (pc) pc.close();
  state.pcs.delete(peerId);
  state.remoteStreams.delete(peerId);
  renderCall();
}

function hideRing() {
  $("ring").hidden = true;
  clearTimeout(state.ringTimer);
  state.ringMode = "";
}

function showIncoming(message) {
  state.ringMode = "in";
  state.ringRoom = message.room;
  state.ringVideo = !!message.video;
  $("ring-text").textContent = message.name + (message.video ? " wants a video call." : " is calling.");
  $("ring-accept").hidden = false;
  $("ring-no").textContent = "Not now";
  $("ring").hidden = false;
  chime();
  clearTimeout(state.ringTimer);
  state.ringTimer = setTimeout(() => answerRing(false), 30000);
}

function showOutgoing(name) {
  state.ringMode = "out";
  $("ring-text").textContent = "Calling " + name + "…";
  $("ring-accept").hidden = true;
  $("ring-no").textContent = "Cancel";
  $("ring").hidden = false;
  clearTimeout(state.ringTimer);
  state.ringTimer = setTimeout(() => {
    send({ type: "ring_cancel" });
    hideRing();
  }, 30000);
}

function answerRing(accept) {
  const room = state.ringRoom;
  const video = state.ringVideo;
  send({ type: "ring_answer", accept });
  hideRing();
  if (accept) joinVoice(room, video);
}

function openDm(id, name) {
  const channel = "dm:" + id;
  if (!state.dms.some((item) => item.userId === id)) {
    state.dms.push({ userId: id, name, channel, unread: false });
  }
  if (!state.messages[channel]) state.messages[channel] = [];
  setActive(channel);
  send({ type: "open_dm", userId: id });
}

function launchGame(id) {
  if (state.me && state.me.local) send({ type: "launch", gameId: id });
  else send({ type: "ask_open", gameId: id });
}

function onChat(message) {
  const channel = message.channel;
  rememberMessage(channel, message);
  if (channel.startsWith("dm:") && !state.dms.some((item) => item.channel === channel)) {
    const other = channel.slice(3);
    state.dms.push({
      userId: other,
      name: message.userId === state.me.id ? "Friend" : message.name,
      channel,
    });
  }
  if (channel !== state.active) {
    state.unread[channel] = (state.unread[channel] || 0) + 1;
    renderChannels();
  } else {
    renderMessages(false);
  }
}

function handle(message) {
  if (message.type === "welcome") {
    state.me = message.you;
    state.code = message.code || state.code;
    state.channels = message.channels || [];
    state.messages = message.messages || {};
    state.dms = message.dms || [];
    state.members = message.members || [];
    state.games = message.games || [];
    for (const dm of state.dms) {
      if (dm.unread) state.unread[dm.channel] = 1;
    }
    $("splash").hidden = true;
    $("gate").hidden = true;
    $("app").hidden = false;
    if (!state.channels.some((item) => item.id === state.active)) state.active = "general";
    setActive(state.active);
    renderAll();
    return;
  }
  if (message.type === "error" && message.error === "code") {
    state.allowReconnect = false;
    localStorage.removeItem("commonroom-code");
    showGate("That code is not right.");
    return;
  }
  if (message.type === "replaced") {
    state.allowReconnect = false;
    toast("Commonroom is open in another window.");
    return;
  }
  if (message.type === "toast") toast(message.text || "");
  if (message.type === "presence") {
    state.members = message.members || [];
    renderPeople();
    renderChannels();
    renderCall();
  }
  if (message.type === "channels") {
    state.channels = message.channels || [];
    renderChannels();
  }
  if (message.type === "chat") onChat(message);
  if (message.type === "dm") {
    state.messages[message.channel] = message.messages || [];
    const dm = state.dms.find((item) => item.channel === message.channel);
    if (dm) dm.name = message.name || dm.name;
    if (state.active === message.channel) renderMessages(true);
    renderChannels();
  }
  if (message.type === "games") {
    state.games = message.games || [];
    renderGames();
  }
  if (message.type === "typing" && message.channel === state.active) {
    $("typing").textContent = message.name + " is typing…";
    clearTimeout(state.typingTimer);
    state.typingTimer = setTimeout(() => {
      $("typing").textContent = "";
    }, 2500);
  }
  if (message.type === "voice_peers") {
    state.voiceRoom = message.room;
    for (const peer of message.peers || []) ensurePeer(peer.id, true);
    renderCall();
  }
  if (message.type === "peer_joined" && message.room === state.voiceRoom && message.peer) {
    ensurePeer(message.peer.id, false);
    renderCall();
  }
  if (message.type === "peer_left") closePeer(message.id);
  if (message.type === "signal") onSignal(message.from, message.data);
  if (message.type === "ring") showIncoming(message);
  if (message.type === "ringing") showOutgoing(message.name || "them");
  if (message.type === "ring_cancel") {
    hideRing();
    toast("The call was canceled.");
  }
  if (message.type === "ring_result") {
    hideRing();
    if (message.accept) joinVoice(message.room, !!message.video);
    else toast(message.name + " said not now.");
  }
  if (message.type === "open_request") {
    state.askId = message.requestId;
    state.askGame = message.gameId;
    $("ask-text").textContent = message.name + " wants to open " + message.gameName + ".";
    $("ask").hidden = false;
  }
  if (message.type === "launched") toast("Opened " + message.name + ".");
}

function connect() {
  if (state.ws) {
    state.ws.onclose = null;
    state.ws.close();
  }
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(proto + "//" + location.host + "/ws");
  state.ws = ws;
  ws.onopen = () => {
    state.allowReconnect = true;
    send({
      type: "hello",
      name: localStorage.getItem("commonroom-name") || "Friend",
      userId: userId(),
      code: state.code || localStorage.getItem("commonroom-code") || "",
    });
  };
  ws.onmessage = (event) => {
    try {
      handle(JSON.parse(event.data));
    } catch (err) {
      // Ignore a broken frame.
    }
  };
  ws.onclose = () => {
    if (!state.allowReconnect) return;
    $("splash").hidden = false;
    $("splash-text").textContent = "Reconnecting…";
    cleanupMedia();
    setTimeout(connect, 1500);
  };
}

async function boot() {
  try {
    const response = await fetch("/api/info");
    state.info = await response.json();
  } catch (err) {
    $("splash-text").textContent = "Commonroom could not start. Quit the app and open it again.";
    return;
  }
  const savedName = localStorage.getItem("commonroom-name") || "";
  $("name").value = savedName;
  const savedCode = localStorage.getItem("commonroom-code") || "";
  if (savedName && (state.info.local || savedCode)) {
    state.code = state.info.local ? state.info.code : savedCode;
    $("splash-text").textContent = "Coming in…";
    connect();
    return;
  }
  showGate();
}

$("gate-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const name = $("name").value.trim();
  if (!name) return;
  localStorage.setItem("commonroom-name", name);
  userId();
  if (state.info && state.info.needsCode) {
    const code = $("code-input").value.trim();
    if (!/^\d{4}$/.test(code)) {
      $("gate-status").textContent = "Type the 4-digit code.";
      return;
    }
    state.code = code;
    localStorage.setItem("commonroom-code", code);
  } else {
    state.code = state.info.code;
  }
  $("gate").hidden = true;
  $("splash").hidden = false;
  $("splash-text").textContent = "Coming in…";
  connect();
});

$("copy-link").addEventListener("click", () => copyText(state.info.url || ""));
$("copy-url").addEventListener("click", () => copyText((state.info && state.info.url) || ""));
$("copy-code").addEventListener("click", () => copyText(state.code || ""));
$("invite").addEventListener("click", () => {
  $("invite-pop").hidden = !$("invite-pop").hidden;
});

$("rail-home").addEventListener("click", () => {
  setTab("chat");
  setActive("general");
});
$("rail-games").addEventListener("click", () => {
  setTab(window.matchMedia("(max-width: 980px)").matches ? "people" : "chat");
  setActive("games");
  $("game-search").focus();
});
$("rail-people").addEventListener("click", () => setTab("people"));

$("new-room").addEventListener("click", () => {
  $("new-room-form").hidden = false;
  $("new-room-name").focus();
});
$("new-room-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const name = $("new-room-name").value.trim();
  if (!name) return;
  send({ type: "new_channel", name });
  $("new-room-name").value = "";
  $("new-room-form").hidden = true;
});

$("sign-out").addEventListener("click", () => {
  state.allowReconnect = false;
  leaveVoice();
  if (state.ws) state.ws.close();
  localStorage.removeItem("commonroom-name");
  $("name").value = "";
  showGate("Pick a name to come back in.");
});

$("composer").addEventListener("submit", (event) => {
  event.preventDefault();
  const text = $("composer-text").value.trim();
  if (!text || state.active === "hangout") return;
  send({ type: "message", channel: state.active, text });
  $("composer-text").value = "";
  $("composer-text").style.height = "auto";
});

$("composer-text").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    $("composer").requestSubmit();
  }
});
$("composer-text").addEventListener("input", () => {
  const box = $("composer-text");
  box.style.height = "auto";
  box.style.height = Math.min(box.scrollHeight, 120) + "px";
  send({ type: "typing", channel: state.active });
});

$("join-voice").addEventListener("click", () => joinVoice("hangout", false));
$("join-video").addEventListener("click", () => joinVoice("hangout", true));
$("call-mute").addEventListener("click", toggleMute);
$("call-cam").addEventListener("click", toggleCamera);
$("call-leave").addEventListener("click", leaveVoice);
$("hear").addEventListener("click", () => {
  for (const video of document.querySelectorAll("video")) video.play().catch(() => {});
  $("hear").hidden = true;
});

$("people").addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  const id = button.dataset.id;
  const name = button.dataset.name || "Friend";
  if (button.dataset.act === "dm") openDm(id, name);
  if (button.dataset.act === "call") send({ type: "ring", to: id, video: false });
  if (button.dataset.act === "video") send({ type: "ring", to: id, video: true });
});

$("library").addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  if (button.dataset.act === "open") launchGame(button.dataset.id);
  if (button.dataset.act === "invite") {
    send({ type: "invite_game", gameId: button.dataset.id });
    setActive("games");
    toast("Invited them in the games room.");
  }
});

$("log").addEventListener("click", (event) => {
  const button = event.target.closest("[data-game]");
  if (button) launchGame(button.dataset.game);
});

$("game-search").addEventListener("input", () => {
  state.gameQuery = $("game-search").value;
  renderGames();
});

$("done-playing").addEventListener("click", () => send({ type: "activity", text: "" }));
$("ring-accept").addEventListener("click", () => answerRing(true));
$("ring-no").addEventListener("click", () => {
  if (state.ringMode === "out") {
    send({ type: "ring_cancel" });
    hideRing();
  } else {
    answerRing(false);
  }
});
$("ask-open").addEventListener("click", () => {
  send({ type: "launch", gameId: state.askGame });
  $("ask").hidden = true;
});
$("ask-no").addEventListener("click", () => {
  send({ type: "open_decline", requestId: state.askId });
  $("ask").hidden = true;
});

setTab("chat");
boot();
