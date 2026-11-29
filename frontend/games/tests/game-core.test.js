"use strict";

const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const assert = require("node:assert/strict");

const root = path.resolve(__dirname, "..");
const context = vm.createContext({ console });
for (const file of ["js/2048-core.js", "js/gomoku-core.js"]) {
  vm.runInContext(fs.readFileSync(path.join(root, file), "utf8"), context, { filename: file });
}

const { Game2048 } = context.Game2048;
const { GomokuGame, findLine } = context.GomokuGame;

test("2048 moves combine equal tiles once", () => {
  const game = new Game2048({ random: seededRandom(1) });
  game.load([2, 2, 2, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]);
  const result = game.move("left");
  assert.equal(result.moved, true);
  assert.deepEqual(Array.from(game.cells.slice(0, 4)), [4, 4, 0, 0]);
  assert.equal(result.gained, 8);
});

test("2048 ignores moves that do not change the board", () => {
  const game = new Game2048({ random: () => 0 });
  game.load([2, 4, 8, 16, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]);
  const before = game.cells.slice();
  const result = game.move("left");
  assert.equal(result.moved, false);
  assert.deepEqual(Array.from(game.cells), Array.from(before));
});

test("2048 detects a full board with no available move", () => {
  const game = new Game2048({ random: seededRandom(2) });
  game.load([2, 4, 2, 4, 4, 2, 4, 2, 2, 4, 2, 4, 4, 2, 4, 2]);
  assert.equal(game.canMove(), false);
  assert.equal(game.over, true);
});

test("2048 reaches 2048", () => {
  const game = new Game2048({ random: seededRandom(3) });
  game.load([1024, 1024, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]);
  const result = game.move("left");
  assert.equal(result.reached2048, true);
  assert.equal(game.won, true);
  assert.equal(game.score, 2048);
});

test("gomoku finds horizontal and diagonal wins", () => {
  const horizontal = [
    [1, 1, 1, 1, 1],
    [0, 0, 0, 0, 0],
    [0, 0, 0, 0, 0],
    [0, 0, 0, 0, 0],
    [0, 0, 0, 0, 0],
  ];
  assert.equal(findLine(horizontal, 0, 0, 1).length, 5);
  const diagonal = Array.from({ length: 5 }, (_, i) => {
    const row = [0, 0, 0, 0, 0];
    row[i] = 2;
    return row;
  });
  const board = Array.from({ length: 15 }, () => Array(15).fill(0));
  diagonal.forEach((row, index) => { board[index].splice(0, row.length, ...row); });
  assert.equal(findLine(board, 0, 0, 2).length, 5);
});

test("gomoku advances turns and protects occupied intersections", () => {
  const game = new GomokuGame();
  assert.equal(game.play(7, 7).ok, true);
  assert.equal(game.cells[7][7], 1);
  assert.equal(game.turn, 2);
  assert.equal(game.play(7, 7).ok, false);
  assert.equal(game.turn, 2);
  assert.equal(game.play(7, 8).ok, true);
  assert.equal(game.cells[8][7], 2);
});

test("gomoku rejects moves after a win", () => {
  const game = new GomokuGame();
  for (let x = 3; x <= 7; x += 1) {
    game.play(x, 7);
    if (x < 7) game.play(x, 8);
  }
  assert.equal(game.winner, 1);
  assert.equal(game.play(8, 8).ok, false);
});

test("gomoku undo restores the previous turn", () => {
  const game = new GomokuGame();
  game.play(7, 7);
  game.play(7, 8);
  game.undo();
  assert.equal(game.cells[7][8], 0);
  assert.equal(game.turn, 2);
  assert.equal(game.moves.length, 1);
});

test("gomoku serialization round-trips the position", () => {
  const game = new GomokuGame();
  game.play(7, 7);
  game.play(8, 8);
  const restored = GomokuGame.restore(game.toJSON());
  assert.deepEqual(restored.cells.map((row) => Array.from(row)), game.cells.map((row) => Array.from(row)));
  assert.equal(restored.turn, game.turn);
  assert.equal(restored.moves.length, 2);
});

function seededRandom(seed) {
  let value = seed;
  return () => {
    value = (value * 16807) % 2147483647;
    return (value - 1) / 2147483646;
  };
}

function test(name, fn) {
  try {
    fn();
    console.log(`ok - ${name}`);
  } catch (error) {
    console.error(`not ok - ${name}`);
    throw error;
  }
}





