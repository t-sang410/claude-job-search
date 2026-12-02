"use strict";
// Node side of tools/candidate_profile.py: where the candidate's own files live.
// profile/ (git-ignored) or JOB_PROFILE_DIR; profile.example/ is a fictional student.

const fs = require("fs");
const path = require("path");
const yaml = require("js-yaml");

const ROOT = path.resolve(__dirname, "..");

function profileDir() {
  let d = process.env.JOB_PROFILE_DIR || path.join(ROOT, "profile");
  if (!path.isAbsolute(d)) d = path.join(ROOT, d);
  if (!fs.existsSync(path.join(d, "profile.yaml")))
    throw new Error(`no profile at ${d}: copy profile.example/ to profile/ and fill it in (or set JOB_PROFILE_DIR)`);
  return d;
}

function profilePath(name) {
  return path.join(profileDir(), name);
}

function settings() {
  return yaml.load(fs.readFileSync(profilePath("profile.yaml"), "utf8")) || {};
}

function basesDir() {
  const d = process.env.COOP_BASES_DIR || settings().bases_dir || "bases";
  return path.isAbsolute(d) ? d : path.join(profileDir(), d);
}

module.exports = { ROOT, profileDir, profilePath, settings, basesDir };
