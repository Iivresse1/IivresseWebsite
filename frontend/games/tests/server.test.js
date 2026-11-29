"use strict";

const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const { WebSocket } = require("ws");
const { server, rooms, close } = require("../server/server.js");

const root = path.resolve(__dirname, "..");
const context = vm.createContext({ console });
vm.runInContext(fs.readFileSync(path.join(root, "js/2048-core.js"), "utf8"), context, { filename: "2048-core.js" });

async function main() {
  const { Game2048 } = context.Game2048;
  const original = new Game2048({ random: () => 0.5 });
  original.load([1024, 1024, 0, 0, 2, 4, 2, 4, 0, 0, 0, 0, 0, 0, 0, 0]);
  original.score = 42;
  const restored = Game2048.restore(original.toJSON(), { random: () => 0.25 });
  assert.deepEqual(Array.from(restored.cells), Array.from(original.cells));
  assert.equal(restored.score, 42);
  assert.equal(restored.won, original.won);
  console.log("ok - 2048 snapshot restores its board and score");

  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  const url = `ws://127.0.0.1:${port}/ws`;
  const alice = await openSocket(url);
  const bob = await openSocket(url);

  alice.socket.send(JSON.stringify({ type: "create", name: "Alice" }));
  const created = await next(alice, "room");
  assert.match(created.code, /^[A-F0-9]{6}$/);
  assert.equal(created.player, 1);
  assert.equal(created.playerCount, 1);

  bob.socket.send(JSON.stringify({ type: "join", code: created.code, name: "Bob" }));
  const joined = await next(bob, "room");
  await next(alice, "presence");
  const joinedPresence = await next(alice, "presence");
  assert.equal(joined.player, 2);
  assert.equal(joinedPresence.playerCount, 2);
  assert.equal(joined.players[0].name, "Alice");
  assert.equal(joined.players[1].name, "Bob");

  alice.socket.send(JSON.stringify({ type: "move", x: 7, y: 7 }));
  const aliceState = await next(alice, "state");
  const bobState = await next(bob, "state");
  assert.equal(aliceState.state.cells[7][7], 1);
  assert.equal(bobState.state.moves.length, 1);

  bob.socket.send(JSON.stringify({ type: "move", x: 7, y: 7 }));
  const occupied = await next(bob, "error");
  assert.match(occupied.message, /已经有棋子/);

  bob.socket.send(JSON.stringify({ type: "undo" }));
  const undoError = await next(bob, "error");
  assert.match(undoError.message, /只能撤回自己/);

  alice.socket.send(JSON.stringify({ type: "undo" }));
  const undone = await next(alice, "state");
  assert.equal(undone.state.moves.length, 0);
  console.log("ok - websocket rooms synchronize moves and enforce ownership");

  alice.socket.send(JSON.stringify({ type: "rematch" }));
  const request = await next(bob, "rematch");
  assert.equal(request.requestedBy, 1);
  bob.socket.send(JSON.stringify({ type: "rematch" }));
  const restarted = await next(bob, "state");
  assert.equal(restarted.state.moves.length, 0);
  assert.equal(joined.player, 2);
  assert.equal(created.player, 1);
  assert.equal(rooms.get(created.code).players.get(1).name, "Alice");
  assert.equal(rooms.get(created.code).players.get(2).name, "Bob");
  console.log("ok - rematch starts a fresh game while keeping player colors");

  alice.socket.close();
  bob.socket.close();
  await close();
}

function openSocket(url) {
  return new Promise((resolve, reject) => {
    const socket = new WebSocket(url);
    const queue = [];
    socket.on("message", (raw) => queue.push(JSON.parse(raw.toString())));
    socket.once("open", () => resolve({ socket, queue }));
    socket.once("error", reject);
  });
}

async function next(client, type) {
  for (let attempt = 0; attempt < 100; attempt += 1) {
    const index = client.queue.findIndex((message) => message.type === type);
    if (index >= 0) return client.queue.splice(index, 1)[0];
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
  throw new Error(`等待 ${type} 消息超时`);
}

main().catch(async (error) => {
  console.error(error);
  await close();
  process.exitCode = 1;
});


