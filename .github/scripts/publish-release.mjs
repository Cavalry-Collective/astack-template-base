#!/usr/bin/env node
/*
 * publish-release.mjs — tag main at the version it declares, and publish it.
 *
 * Teams create their repos from main, so merging is what ships a change. The
 * tag and the GitHub release are the record of what shipped, written from what
 * is already in the tree: the newest version in CHANGELOG.md and its entry.
 *
 * Keyed on the tag rather than the diff, so it is safe to re-run and does not
 * care how the commit reached main. A commit whose version is already tagged
 * publishes nothing.
 *
 * Run on a push to main with GH_TOKEN set.
 */
import { execFileSync } from "node:child_process"
import { readFileSync } from "node:fs"
import { latestVersion, sectionFor } from "./changelog.mjs"

const CHANGELOG = "CHANGELOG.md"

const gh = (...args) => execFileSync("gh", args, { encoding: "utf8" })

const changelog = readFileSync(CHANGELOG, "utf8")
const version = latestVersion(changelog)
if (version === null) {
  console.error(`${CHANGELOG} has no "## X.Y.Z" heading, so there is no version to publish.`)
  process.exit(1)
}
const tag = `v${version}`

try {
  gh("release", "view", tag, "--json", "tagName")
  console.log(`${tag} is already published. Nothing to do.`)
  process.exit(0)
} catch {
  // No release under that tag yet, which is the case this runs for.
}

// Written by a person, so it is published as-is rather than regenerated from commits.
const notes = sectionFor(changelog, version)

gh(
  "release", "create", tag,
  "--target", process.env.GITHUB_SHA,
  "--title", tag,
  "--notes", notes,
)

console.log(`Published ${tag}.`)
