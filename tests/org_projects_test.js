"use strict";

var assert = require("assert");
var OrgTodo = require("../todo/org.js");

var AGENDA = [
  "* Now (NEXT)",
  "** NEXT Set total budget   :wedding:",
  "",
  "* Waitlist",
  "",
  "* Done",
  ""
].join("\n");
var INBOX = ["* Inbox", "** TODO Ask venue about tents", "   captured [2026-12-06 Sun 10:00]", ""].join("\n");
var PROJECTS = [
  "#+TITLE: Projects",
  "",
  "* Wedding: pick venue   :wedding:",
  "  Ref: notes",
  "** TODO Price flights",
  "** TODO Tour venues",
  "",
  "* Trip   :trip:",
  "** TODO Book hotel",
  ""
].join("\n");

function load() {
  return {
    agendaDoc: OrgTodo.parseOrgFile(AGENDA, "agenda"),
    inboxDoc: OrgTodo.parseOrgFile(INBOX, "inbox"),
    projectsDoc: OrgTodo.parseOrgFile(PROJECTS, "projects")
  };
}

// 1. Lossless round trip and section name/tags
var st = load();
assert.strictEqual(OrgTodo.serializeOrgFile(st.projectsDoc), PROJECTS);
assert.strictEqual(st.projectsDoc.sections[0].name, "Wedding: pick venue");
assert.strictEqual(st.projectsDoc.sections[0].tags, ":wedding:");
console.log("PASS projects.org round-trips; section name and tags parsed");

// 2. Summary: NEXT linked by tag; untagged-NEXT project is stuck
var sum = OrgTodo.getBoardSummary(st);
assert.strictEqual(sum.projects.length, 2);
assert.strictEqual(sum.projects[0].stuck, false);
assert.strictEqual(sum.projects[0].nextItems[0].title, "Set total budget");
assert.strictEqual(sum.projects[0].items.length, 2);
assert.strictEqual(sum.projects[1].stuck, true);
console.log("PASS summary links NEXT by tag and flags stuck projects");

// 3. Project task -> Now carries the project tag, touches agenda + projects
var id = sum.projects[1].items[0].id;
var res = OrgTodo.moveItem(st, id, "now");
assert.ok(res.ok);
assert.deepStrictEqual(res.changedFiles.sort(), ["agenda", "projects"]);
var agendaText = OrgTodo.serializeOrgFile(st.agendaDoc);
assert.ok(agendaText.indexOf("** NEXT Book hotel   :trip:") !== -1, agendaText);
assert.strictEqual(OrgTodo.getBoardSummary(st).projects[1].stuck, false);
assert.strictEqual(OrgTodo.getBoardSummary(st).projects[1].items.length, 0);
console.log("PASS project task -> Now is tagged with the project");

// 4. Inbox -> project appends as TODO; body kept; touches inbox + projects
st = load();
var inId = OrgTodo.getBoardSummary(st).inbox[0].id;
res = OrgTodo.moveItem(st, inId, "project", { projectName: "Wedding: pick venue" });
assert.ok(res.ok);
assert.deepStrictEqual(res.changedFiles.sort(), ["inbox", "projects"]);
var projText = OrgTodo.serializeOrgFile(st.projectsDoc);
assert.ok(projText.indexOf("** TODO Tour venues\n** TODO Ask venue about tents\n   captured [2026-12-06 Sun 10:00]\n\n* Trip") !== -1, projText);
assert.strictEqual(OrgTodo.getBoardSummary(st).inbox.length, 0);
console.log("PASS inbox -> project appends TODO under the project");

// 5. Now -> its own project drops the duplicate tag
st = load();
var nowId = OrgTodo.getBoardSummary(st).now[0].id;
res = OrgTodo.moveItem(st, nowId, "project", { projectName: "Wedding: pick venue" });
assert.ok(res.ok);
assert.ok(OrgTodo.serializeOrgFile(st.projectsDoc).indexOf("** TODO Set total budget\n") !== -1);
console.log("PASS Now -> project drops the redundant project tag");

// 6. Project task -> Done lands in agenda Done with CLOSED
st = load();
id = OrgTodo.getBoardSummary(st).projects[0].items[0].id;
res = OrgTodo.moveItem(st, id, "done", { now: new Date(2026, 11, 6) });
assert.ok(res.ok);
var done = OrgTodo.getBoardSummary(st).done[0];
assert.strictEqual(done.title, "Price flights");
assert.strictEqual(done.closed, "2026-12-06");
console.log("PASS project task -> Done goes to agenda Done");

// 7. Unknown project and missing projects.org are rejected
st = load();
inId = OrgTodo.getBoardSummary(st).inbox[0].id;
assert.strictEqual(OrgTodo.moveItem(st, inId, "project", { projectName: "Nope" }).error, "NO_PROJECT");
st.projectsDoc = null;
assert.strictEqual(OrgTodo.getBoardSummary(st).projects.length, 0);
console.log("PASS missing project / projects.org handled");

// 8. Fingerprint finds project items after re-parse (conflict replay)
st = load();
var loc = OrgTodo.findItemLocation(st, OrgTodo.getBoardSummary(st).projects[0].items[1].id);
var fp = OrgTodo.fingerprintItem(loc);
var fresh = load();
var found = OrgTodo.findItemByFingerprint(fresh, fp);
assert.strictEqual(OrgTodo.findItemLocation(fresh, found).item.title, "Tour venues");
console.log("PASS fingerprint replay finds project items");

// 9. TODO state: tagged item goes back to its project; untagged goes to Inbox; project TODO is a no-op
st = load();
var sum9 = OrgTodo.getBoardSummary(st);
assert.strictEqual(sum9.todo.length, 3);
var tid = sum9.projects[1].items[0].id;
OrgTodo.moveItem(st, tid, "now");
var nid = OrgTodo.getBoardSummary(st).now.filter(function (i) { return i.title === "Book hotel"; })[0].id;
res = OrgTodo.moveItem(st, nid, "todo");
assert.ok(res.ok);
assert.deepStrictEqual(res.changedFiles.sort(), ["agenda", "projects"]);
assert.ok(OrgTodo.serializeOrgFile(st.projectsDoc).indexOf("** TODO Book hotel\n") !== -1);
assert.strictEqual(OrgTodo.getBoardSummary(st).todo.length, 3);
assert.strictEqual(OrgTodo.moveItem(st, OrgTodo.getBoardSummary(st).todo[0].id, "todo").error, "NOOP");
var plain = OrgTodo.getBoardSummary(st).now[0];
if (plain) {
  plain.tags = "";
  res = OrgTodo.moveItem(st, plain.id, "todo");
  assert.ok(res.ok);
  assert.deepStrictEqual(res.changedFiles.sort(), ["agenda", "inbox"]);
}
console.log("PASS TODO state returns to project (by tag) or Inbox");

console.log("All 9 org_projects tests passed.");
