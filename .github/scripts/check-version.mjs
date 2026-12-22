#!/usr/bin/env node
/*
 * check-version.mjs — "does this pull request ship what it changed?"
 *
 * Teams create their repos from main and pull later changes by release. A
 * change to what a created repo runs that adds no release reaches main
 * unrecorded, and nobody downstream can tell they are behind.
 *
 * So a pull request that changes the template itself must add a newer version
 * to CHANGELOG.md. Docs, tests and this folder need none.
 *
 * Run on a pull request with BASE_SHA set to the base of the branch.
 */
import { execFileSync } from "node:child_process"
import { readFileSync } from "node:fs"
import { latestVersion } from "./changelog.mjs"

const CHANGELOG = "CHANGELOG.md"
// What a repo created from the template runs or reads.
const SHIPPED = ["runtime/", "presets/", "soul/", "plugins/", "skills/", "setup/", "deploy/",
  "scripts/", "tools/", "CLAUDE.md"]
const SEMVER = /^(\d+)\.(\d+)\.(\d+)$/

const git = (...args) => execFileSync("git", args, { encoding: "utf8" })

const fail = (...lines) => {
  for (const line of lines) console.error(line)
  process.exit(1)
}

const parse = (version, where) => {
  const match = SEMVER.exec(version ?? "")
  if (!match) fail(`${where} declares ${JSON.stringify(version)}, which is not a MAJOR.MINOR.PATCH version.`)
  return match.slice(1, 4).map(Number)
}

const isHigher = (candidate, current) => {
  for (let part = 0; part < 3; part++) {
    if (candidate[part] !== current[part]) return candidate[part] > current[part]
  }
  return false
}

const base = process.env.BASE_SHA
if (!base) fail("BASE_SHA is not set, so there is nothing to compare this branch against.")

const changed = git("diff", "--name-only", `${base}...HEAD`).split("\n").filter(Boolean)
const shipped = changed.filter(file => SHIPPED.some(prefix => file === prefix || file.startsWith(prefix)))

if (shipped.length === 0) {
  console.log("Nothing a created repo runs changed, so this needs no version.")
  process.exit(0)
}

const declared = latestVersion(readFileSync(CHANGELOG, "utf8"))
let previous = null
try {
  previous = latestVersion(git("show", `${base}:${CHANGELOG}`))
} catch {
  console.log(`${CHANGELOG} does not exist at the base of this branch.`)
}

if (declared === null) fail(`${CHANGELOG} has no "## X.Y.Z" heading.`)

if (previous !== null && !isHigher(parse(declared, CHANGELOG), parse(previous, `${CHANGELOG} at the base`))) {
  fail(
    `${shipped.length} file(s) that created repos run changed, but the newest version in`,
    `${CHANGELOG} is still ${previous}, so the change ships unrecorded.`,
    "",
    `Add a section starting "## X.Y.Z — YYYY-MM-DD" above ${previous}:`,
    "MAJOR for a change that breaks an existing agent.yaml, project.yaml or host.",
    "MINOR for new behaviour. PATCH for a fix.",
    "",
    "Changed here:",
    ...shipped.map(file => `  ${file}`),
  )
}

console.log(`Ships ${declared}, and ${CHANGELOG} says what is in it.`)
