"use strict";

const http = require("node:http");
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const { URL } = require("node:url");
const { WebSocketServer, WebSocket } = require("ws");
const { GomokuGame } = require("../js/gomoku-core.js");

const HOST = process.env.HOST || "0.0.0.0";
const PORT = Number(process.env.PORT) || 4173;
const PUBLIC_ROOT = path.resolve(__dirname, "..");
const ROOM_TTL = 4 * 60 * 60 * 1000;
const rooms = new Map();

const MIME_TYPES = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".png": "image/png",
  ".svg": "image/svg+xml",
  ".ttf": "font/ttf",
  ".ico": "image/x-icon",
};

const server = http.createServer(serveFile);
const sockets = new WebSocketServer({ server, path: "/ws" });

sockets.on("connection", (socket) => {
  socket.roomCode = "";
  socket.player = 0;
  socket.alive = true;

  socket.on("pong", () => {
    socket.alive = true;
  });
  socket.on("message", (raw) => handleMessage(socket, raw));
  socket.on("close", () => handleDisconnect(socket));
  socket.on("error", () => handleDisconnect(socket));
});

const heartbeat = setInterval(() => {
  sockets.clients.forEach((socket) => {
    if (!socket.alive) return socket.terminate();
    socket.alive = false;
    socket.ping();
  });
  pruneRooms();
}, 30000);
heartbeat.unref();

if (require.main === module) {
  server.listen(PORT, HOST, () => {
    console.log(`Leisure Game Room running at http://localhost:${PORT}`);
    console.log("局域网联机：其他设备访问本机局域网 IP 的同一端口。");
  });
}

function serveFile(request, response) {
  let pathname;
  try {
    const url = new URL(request.url, `http://${request.headers.host || "localhost"}`);
    pathname = decodeURIComponent(url.pathname);
  } catch {
    return send(response, 400, "Bad request");
  }

  if (request.method !== "GET" && request.method !== "HEAD") return send(response, 405, "Method not allowed");
  if (pathname === "/" || pathname === "") pathname = "/index.html";

  const file = path.resolve(PUBLIC_ROOT, `.${pathname}`);
  if (file !== PUBLIC_ROOT && !file.startsWith(`${PUBLIC_ROOT}${path.sep}`)) return send(response, 403, "Forbidden");
  if (["server", "tests", "node_modules"].some((directory) => file.startsWith(path.join(PUBLIC_ROOT, directory)))) {
    return send(response, 404, "Not found");
  }

  fs.stat(file, (statError, stat) => {
    if (statError || !stat.isFile()) return send(response, 404, "Not found");
    response.writeHead(200, {
      "Content-Type": MIME_TYPES[path.extname(file).toLowerCase()] || "application/octet-stream",
      "Cache-Control": "no-cache",
      "X-Content-Type-Options": "nosniff",
      "Referrer-Policy": "no-referrer",
    });
    if (request.method === "HEAD") return response.end();
    fs.createReadStream(file).pipe(response);
  });
}

function send(response, status, message) {
  response.writeHead(status, { "Content-Type": "text/plain; charset=utf-8" });
  response.end(message);
}

function handleMessage(socket, raw) {
  let message;
  try {
    message = JSON.parse(raw.toString());
  } catch {
    return sendError(socket, "消息格式无效");
  }
  if (!message || typeof message.type !== "string") return sendError(socket, "消息类型无效");

  switch (message.type) {
    case "create":
      return createRoom(socket, message);
    case "join":
      return joinRoom(socket, message);
    case "move":
      return playMove(socket, message);
    case "undo":
      return undoMove(socket);
    case "rematch":
      return requestRematch(socket);
    case "leave":
      return leaveRoom(socket);
    case "ping":
      return send(socket, { type: "pong" });
    default:
      return sendError(socket, "未知操作");
  }
}

function createRoom(socket, { name }) {
  leaveRoom(socket);
  let code;
  do code = randomCode(); while (rooms.has(code));

  const room = {
    code,
    game: new GomokuGame(),
    players: new Map(),
    spectators: new Set(),
    rematch: new Set(),
    updatedAt: Date.now(),
  };
  rooms.set(code, room);
  const player = joinAsPlayer(room, socket, name);
  if (!player) return sendError(socket, "房间创建失败");

  send(socket, {
    type: "room",
    code,
    player: player.id,
    playerName: player.name,
    players: roomPlayers(room),
    playerCount: room.players.size,
    state: room.game.toJSON(),
  });
  notify(room, { type: "presence", players: roomPlayers(room), playerCount: room.players.size });
}

function joinRoom(socket, { code, name }) {
  const normalized = String(code || "").trim().toUpperCase();
  const room = rooms.get(normalized);
  if (!room) return sendError(socket, "房间不存在，请核对房间码");

  leaveRoom(socket);
  if (room.players.size >= 2) {
    room.spectators.add(socket);
    socket.roomCode = room.code;
    socket.player = 0;
    send(socket, {
      type: "room",
      code: room.code,
      player: 0,
      players: roomPlayers(room),
      playerCount: room.players.size,
      state: room.game.toJSON(),
      spectator: true,
    });
    return;
  }

  const player = joinAsPlayer(room, socket, name);
  if (!player) return sendError(socket, "加入房间失败");
  send(socket, {
    type: "room",
    code: room.code,
    player: player.id,
    playerName: player.name,
    players: roomPlayers(room),
    playerCount: room.players.size,
    state: room.game.toJSON(),
  });
  notify(room, { type: "presence", players: roomPlayers(room), playerCount: room.players.size });
}

function joinAsPlayer(room, socket, rawName) {
  for (const player of [1, 2]) {
    if (!room.players.has(player)) {
      const name = normalizeName(rawName, player);
      socket.roomCode = room.code;
      socket.player = player;
      room.players.set(player, { socket, name });
      room.updatedAt = Date.now();
      return { id: player, name };
    }
  }
  return null;
}

function playMove(socket, { x, y, moveId }) {
  const room = rooms.get(socket.roomCode);
  if (!room) return sendError(socket, "房间已关闭");
  if (!socket.player) return sendError(socket, "观战席不能落子");
  if (room.game.turn !== socket.player) return sendError(socket, "还没轮到你落子");
  if (room.game.winner) return sendError(socket, "本局已经结束");

  const result = room.game.play(Number(x), Number(y));
  if (!result.ok) {
    const reason = result.reason === "occupied" ? "这个交叉点已经有棋子" : "落子位置无效";
    return sendError(socket, reason, moveId);
  }
  room.updatedAt = Date.now();
  broadcast(room, {
    type: "state",
    state: room.game.toJSON(),
    players: roomPlayers(room),
    moveId,
    playerCount: room.players.size,
  });
}

function undoMove(socket) {
  const room = rooms.get(socket.roomCode);
  if (!room) return sendError(socket, "房间已关闭");
  if (!socket.player) return sendError(socket, "观战席不能悔棋");
  const lastMove = room.game.moves.at(-1);
  if (!lastMove) return sendError(socket, "当前没有可撤回的落子");
  if (lastMove.player !== socket.player) return sendError(socket, "只能撤回自己刚落下的棋子");
  room.rematch.clear();
  room.game.undo();
  room.updatedAt = Date.now();
  broadcast(room, { type: "state", state: room.game.toJSON(), message: "已撤回上一步" });
}

function requestRematch(socket) {
  const room = rooms.get(socket.roomCode);
  if (!room) return sendError(socket, "房间已关闭");
  if (!socket.player) return sendError(socket, "观战席不能发起新局");
  if (room.players.size !== 2) return sendError(socket, "等待对手加入后再开新局");
  room.rematch.add(socket.player);
  if (room.rematch.size === 2) {
    room.game.reset();
    room.rematch.clear();
    room.updatedAt = Date.now();
    return broadcast(room, {
      type: "state",
      state: room.game.toJSON(),
      players: roomPlayers(room),
      playerCount: room.players.size,
      message: "新一局开始，黑棋先行",
    });
  }
  broadcast(room, {
    type: "rematch",
    requestedBy: socket.player,
    waiting: true,
    message: "对方想再来一局",
  });
}

function leaveRoom(socket) {
  const room = rooms.get(socket.roomCode);
  if (!room) return;
  room.players.delete(socket.player);
  room.spectators.delete(socket);
  room.rematch.clear();
  socket.roomCode = "";
  socket.player = 0;
  if (!room.players.size && !room.spectators.size) {
    rooms.delete(room.code);
    return;
  }
  room.updatedAt = Date.now();
  notify(room, { type: "presence", players: roomPlayers(room), playerCount: room.players.size, message: "对手已离开房间" });
}

function handleDisconnect(socket) {
  const room = rooms.get(socket.roomCode);
  if (!room) return;
  if (room.players.get(socket.player)?.socket === socket) {
    socket.roomCode = room.code;
    socket.player = socket.player;
  }
  leaveRoom(socket);
}

function notify(room, payload) {
  const recipients = [...room.players.values()].map((entry) => entry.socket);
  room.spectators.forEach((socket) => recipients.push(socket));
  recipients.forEach((recipient) => send(recipient, payload));
}

function broadcast(room, payload) {
  notify(room, payload);
}

function send(socket, payload) {
  if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(payload));
}

function sendError(socket, message, requestId) {
  send(socket, { type: "error", message, requestId });
}

function roomPlayers(room) {
  return [1, 2].map((id) => ({ id, name: room.players.get(id)?.name || null }));
}

function normalizeName(rawName, player) {
  const name = String(rawName || "").trim().slice(0, 20).replace(/[<>&"]/g, "");
  return name || (player === 1 ? "黑棋玩家" : "白棋玩家");
}

function randomCode() {
  return crypto.randomBytes(3).toString("hex").toUpperCase();
}

function pruneRooms() {
  const cutoff = Date.now() - ROOM_TTL;
  for (const [code, room] of rooms) {
    const hasOpenPlayer = [...room.players.values()].some(({ socket }) => socket.readyState === WebSocket.OPEN);
    if (!hasOpenPlayer && room.updatedAt < cutoff) rooms.delete(code);
  }
}

function close() {
  clearInterval(heartbeat);
  sockets.clients.forEach((socket) => socket.terminate());
  sockets.close(() => server.close());
}

module.exports = { server, rooms, close, randomCode, roomPlayers };



