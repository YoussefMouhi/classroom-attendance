"use strict";

const $ = (selector, root = document) => root.querySelector(selector);
const all = (selector, root = document) => [...root.querySelectorAll(selector)];
const escapeHtml = value => String(value ?? "").replace(/[&<>"']/g, character => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[character]));
const e = escapeHtml;
const csrf = $('meta[name="csrf-token"]').content;
const statuses = ["Pending review", "Present", "Absent", "Late", "Excused"];
const today = () => new Intl.DateTimeFormat("sv-SE", {timeZone: "Africa/Casablanca"}).format();
const data = form => Object.fromEntries(new FormData(form));
const main = $("#main");
let toastTimer;
let generation = 0;
let renderedRoute;

async function api(path, method = "GET", payload) {
  const response = await fetch("/api" + path, {
    method, headers: {"Content-Type": "application/json", "X-CSRF-Token": csrf},
    body: payload === undefined ? undefined : JSON.stringify(payload),
  });
  const result = await response.json();
  if (!response.ok) throw Object.assign(new Error(result.error || "The request could not be completed."), {status: response.status});
  return result;
}

function toast(message) {
  const node = $("#toast");
  node.textContent = message;
  node.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { node.hidden = true; }, 4200);
}

function bindForm(selector, action, error = toast) {
  const form = $(selector);
  if (!form) return;
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const button = $('button[type="submit"], button:not([type])', form);
    if (button) button.disabled = true;
    try { await action(form); }
    catch (failure) { error(failure.message); }
    finally { if (button) button.disabled = false; }
  });
}

function input(label, name, type = "text", value = "", required = true) {
  return `<label>${e(label)}<input name="${name}" type="${type}" value="${e(value)}" ${required ? "required" : ""}></label>`;
}
function select(label, name, options, value = "") {
  return `<label>${e(label)}<select name="${name}">${options.map(([id, text]) =>
    `<option value="${e(id)}" ${String(id) === String(value) ? "selected" : ""}>${e(text)}</option>`).join("")}</select></label>`;
}
const card = (label, content) => `<section class="card"><h2>${e(label)}</h2>${content}</section>`;
const link = (name, target, primary = false) => `<a class="button ${primary ? "primary" : ""}" href="${target}">${e(name)}</a>`;
const pill = status => `<span class="pill" data-status="${e(status)}">${e(status)}</span>`;
const button = text => `<button class="primary" type="submit">${e(text)}</button>`;
const options = items => items.map(item => [item.id, item.name || `${item.day} · ${item.class_name} · ${item.start}`]);
const params = values => new URLSearchParams(Object.entries(values).filter(([, value]) => value !== "")).toString();
const empty = message => `<p class="empty">${e(message)}</p>`;

function table(headings, rows, message = "No records yet.") {
  if (!rows.length) return empty(message);
  return `<div class="table-wrap"><table><thead><tr>${headings.map(title => `<th scope="col">${e(title)}</th>`).join("")}</tr></thead>
    <tbody>${rows.map(row => `<tr>${row.map(value => `<td>${value}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}
function heading(title, description) {
  return `<div class="heading"><p class="kicker">Attendance workspace</p><h1>${e(title)}</h1><p>${e(description)}</p></div>`;
}
function sessionTable(items) {
  return table(["Class", "Module", "Date", "Time", "Teacher", "Attended", "State"], items.map(item => [
    `<a href="#attendance/${item.id}">${e(item.class_name)}</a>`, e(item.module), e(item.day),
    `${e(item.start)}–${e(item.end)}`, e(item.teacher), `${item.attended}/${item.roster}`, pill(item.state),
  ]));
}

function sessionBrowser(items) {
  if (!items.length) return empty("No sessions yet.");
  const classOptions = [...new Map(items.map(item => [item.class_id, item.class_name]))];
  return `<div class="actions session-filters">
    ${select("Class","session-class",[["","All classes"], ...classOptions])}
    ${select("Status","session-state",[["","All statuses"],["draft","Draft"],["active","Active"],["completed","Completed"],["finalized","Finalized"]])}
    </div><p id="session-result-count" role="status">${items.length} sessions</p>
    <div id="session-results">${sessionTable(items)}</div>`;
}

function bindSessionBrowser(items) {
  const classFilter = $('[name="session-class"]');
  if (!classFilter) return;
  const stateFilter = $('[name="session-state"]');
  function update() {
    const visible = items.filter(row => (!classFilter.value || String(row.class_id) === classFilter.value) &&
      (!stateFilter.value || row.state === stateFilter.value));
    $("#session-results").innerHTML = visible.length ? sessionTable(visible) : empty("No sessions match these filters.");
    $("#session-result-count").textContent = `${visible.length} of ${items.length} sessions`;
  }
  classFilter.addEventListener("change", update);
  stateFilter.addEventListener("change", update);
}

function rates(rows, field) {
  const groups = new Map();
  for (const row of rows) {
    const key = String(row[field]);
    const entry = groups.get(key) || [0, 0];
    if (["Present", "Late"].includes(row.status)) entry[0] += row.total;
    if (["Present", "Late", "Absent"].includes(row.status)) entry[1] += row.total;
    groups.set(key, entry);
  }
  const rated = [...groups].filter(([, [, denominator]]) => denominator > 0);
  if (!rated.length) return empty("Attendance rates appear after records are reviewed.");
  return `<div class="trend">${rated.map(([name, [yes, total]]) => {
    const rate = Math.round(100 * yes / total);
    return `<div><span>${e(name)}</span><meter min="0" max="100" value="${rate}" aria-label="${e(name)}"></meter><span>${rate}%</span></div>`;
  }).join("")}</div>`;
}

async function dashboard() {
  const day = today();
  const [stats, sessions] = await Promise.all([api("/analytics?" + params({today: day})), api("/sessions")]);
  const records = stats.results.filter(item => item.day === day);
  const counts = status => records.filter(item => item.status === status).reduce((sum, item) => sum + item.total, 0);
  const attended = counts("Present") + counts("Late");
  const reviewed = attended + counts("Absent");
  const metrics = [["Active students", stats.students], ["Classes", stats.classes],
    ["Today's sessions", stats.today], ["Today's attendance", reviewed ? Math.round(100 * attended / reviewed) + "%" : "—"]];
  return {
    html: `<div class="dashboard-reveal">
      ${heading("Dashboard", "Review attendance and prepare for your next class.")}
      <div class="metrics">${metrics.map(([label, value]) => `<div class="metric">
        <span>${e(label)}</span><strong><span class="metric-accessible">${e(value)}</span><span class="metric-value" aria-hidden="true">${e(value)}</span></strong>
      </div>`).join("")}</div>
      <div class="actions">${link("Create a session", "#sessions", true)}${link("Manage students", "#students")}${link("Download reports", "#reports")}</div>
      <div class="split">${card("Attendance trend", rates(stats.results.slice(-40), "day"))}
      ${card("Sessions requiring review", sessionTable(sessions.items.filter(x => ["active","completed"].includes(x.state)).slice(0,5)))}</div>
      ${card("Recent sessions", sessionTable(sessions.items.slice(0, 8)))}
      <div class="dashboard-replay"><button type="button" id="dashboard-replay">↻ Replay animation</button></div>
    </div>`,
    bind: bindDashboardReveal,
  };
}

function addSketchPanels(root) {
  const pencil = `<svg class="dashboard-pencil" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
    <path class="draft-guides" pathLength="100" d="M0 10 H100 M0 23 H100 M0 80 H100" />
    <path class="draft-guides draft-crosslines" pathLength="100" d="M10 0 V100 M33 0 V100 M66 0 V100 M90 0 V100 M4 5 H11 M7 2 V8 M89 95 H96 M93 92 V98" />
    <path class="draft-details" pathLength="100" d="M8 18 H40 V25 H8 Z M8 36 H22 V54 H8 Z M25 36 H46 M25 44 H63 M8 67 H92 M8 75 H70 M8 83 H84" />
    <path pathLength="100" d="M5 0.7 L43 1.1 94 0.8 Q99 1 99.2 5 L98.6 54 99.1 94 Q99 99 94 99 L51 98.6 6 99.1 Q1 99 1 94 L1.3 55 0.9 6 Q1 1 5 0.7 Z" />
  </svg>`;
  all(".metric, .card", root).forEach((card, index) => {
    if (root === main) card.style.setProperty("--reveal-at", `${620 + Math.min(index, 4) * 110}ms`);
    card.insertAdjacentHTML("afterbegin", pencil);
  });
}

function bindDashboardReveal() {
  const root = $(".dashboard-reveal");
  const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
  addSketchPanels(root);
  const values = all(".metric-value", root).flatMap(node => {
    const exact = node.textContent;
    if (!/^\d+%?$/.test(exact)) return [];
    const delay = parseFloat(getComputedStyle(node.closest(".metric")).getPropertyValue("--reveal-at"));
    return [{node, exact, delay, number: parseInt(exact, 10), suffix: exact.endsWith("%") ? "%" : ""}];
  });

  let frame;
  function play() {
    cancelAnimationFrame(frame);
    root.classList.remove("is-sketching");
    values.forEach(({node, exact}) => { node.textContent = exact; });
    if (reducedMotion.matches) return;
    // Force a fresh layout so replay restarts the CSS stroke animations.
    void root.offsetWidth;
    root.classList.add("is-sketching");
    const start = performance.now();
    values.forEach(({node, suffix}) => { node.textContent = "0" + suffix; });
    function animate(now) {
      if (!root.isConnected) return;
      for (const {node, exact, delay, number, suffix} of values) {
        const progress = reducedMotion.matches ? 1 : Math.max(0, Math.min(1, (now - start - delay) / 620));
        node.textContent = progress === 1 ? exact : Math.round(number * (1 - (1 - progress) ** 3)) + suffix;
      }
      if (!reducedMotion.matches && now - start < Math.max(0, ...values.map(value => value.delay + 620))) {
        frame = requestAnimationFrame(animate);
      }
    }
    frame = requestAnimationFrame(animate);
  }

  $("#dashboard-replay").addEventListener("click", play);
  play();
}

function csvStudents(text) {
  const matrix = [];
  let row = [], value = "", quoted = false;
  for (let index = 0; index < text.length; index++) {
    const ch = text[index];
    if (ch === '"' && quoted && text[index + 1] === '"') { value += '"'; index++; }
    else if (ch === '"') quoted = !quoted;
    else if (!quoted && [",","\n","\r"].includes(ch)) {
      row.push(value); value = "";
      if (ch !== ",") {
        if (ch === "\r" && text[index + 1] === "\n") index++;
        if (row.some(Boolean)) matrix.push(row);
        row = [];
      }
    } else value += ch;
  }
  if (quoted) throw new Error("The CSV contains an unmatched quote.");
  if (row.length || value) matrix.push([...row, value]);
  const headers = (matrix.shift() || []).map(value => value.trim());
  if (!headers.includes("id_code") || !headers.includes("name")) throw new Error("CSV headers must include id_code and name.");
  return matrix.map(row => Object.fromEntries(headers.map((key, index) => [key, row[index] || ""])));
}

let stopCamera = () => {};

function cameraControls(scanLabel) {
  return `<div class="actions"><button id="camera-start" type="button" class="primary">Start camera</button>
    <button id="camera-stop" type="button" disabled>Stop camera</button>
    ${scanLabel ? `<button id="camera-capture" type="button" disabled>${scanLabel}</button>` : ""}</div>
    <div class="camera-view">
      <video id="camera-preview" class="camera-preview" autoplay playsinline muted hidden></video>
      ${scanLabel ? "" : `<canvas id="camera-face-box" class="camera-face-box" aria-hidden="true"></canvas><div id="camera-match" class="camera-match" hidden aria-hidden="true">
        <span class="camera-match-icon">✓</span>
        <span><strong id="camera-match-name"></strong><span id="camera-match-label"></span></span>
      </div>`}
    </div>
    <p id="camera-message" role="status">Camera is off.</p>`;
}

function encodeFaceFrame(source, width, height, canvas, limit = 800) {
  const scale = Math.min(1, limit / width, limit / height);
  canvas.width = Math.max(1, Math.round(width * scale));
  canvas.height = Math.max(1, Math.round(height * scale));
  canvas.getContext("2d").drawImage(source, 0, 0, canvas.width, canvas.height);
  return canvas.toDataURL("image/jpeg", 0.8).split(",")[1];
}

function bindCamera(scan, locate) {
  const continuous = Boolean(locate);
  const video = $("#camera-preview");
  if (!video) return;
  const status = $("#camera-message");
  const start = $("#camera-start");
  const stop = $("#camera-stop");
  const capture = $("#camera-capture");
  const canvas = document.createElement("canvas");
  let cameraStream;
  let running = false;
  let cancelPendingFrame;
  let matchTimer;
  let trackingTimer;
  let trackedBox;
  let recognitionColor;
  let lastRecognitionAt = 0;
  let lastTrackedAt = 0;
  const matchHoldMs = 900;
  const trackingReacquireMs = 250;
  const trackingCanvas = document.createElement("canvas");

  function overlaps(first, second) {
    if (!first || !second) return false;
    return first[0] < second[0] + second[2] && second[0] < first[0] + first[2] &&
      first[1] < second[1] + second[3] && second[1] < first[1] + first[3];
  }

  function hasRecentMatch(now) {
    return Boolean(trackedBox && recognitionColor && recognitionColor !== "uncertain" &&
      now - lastRecognitionAt < matchHoldMs && now - lastTrackedAt < trackingReacquireMs);
  }

  function setRecognitionBox(box, result) {
    const now = performance.now();
    if (result === "uncertain" && overlaps(trackedBox, box) && hasRecentMatch(now)) return false;
    if (overlaps(trackedBox, box) && now - lastTrackedAt < trackingReacquireMs) {
      recognitionColor = result;
      lastRecognitionAt = now;
      drawFaceBox(trackedBox, result);
    }
    return true;
  }

  async function trackFace(expected) {
    if (!running || expected !== tick) return;
    const startedAt = performance.now();
    try {
      if (video.readyState < 2) return;
      const frame = encodeFaceFrame(video, video.videoWidth, video.videoHeight, trackingCanvas, 320);
      const {box} = await locate(frame);
      if (!running || expected !== tick) return;
      const now = performance.now();
      if (now - lastTrackedAt >= trackingReacquireMs ||
          (box && !overlaps(trackedBox, box)) || now - lastRecognitionAt > 3500) {
        recognitionColor = undefined;
      }
      if (box) {
        trackedBox = box;
        lastTrackedAt = now;
      }
      drawFaceBox(box, recognitionColor);
    } catch {
      if (!running || expected !== tick) return;
      trackedBox = recognitionColor = undefined;
      drawFaceBox(null);
    } finally {
      if (running && expected === tick) {
        trackingTimer = setTimeout(() => trackFace(expected), Math.max(0, 83 - (performance.now() - startedAt)));
      }
    }
  }
  const matchBanner = $("#camera-match");
  const faceBox = $("#camera-face-box");
  function drawFaceBox(box, result) {
    if (!faceBox) return;
    const width = Math.round(video.clientWidth);
    const height = Math.round(video.clientHeight);
    faceBox.width = width;
    faceBox.height = height;
    if (!result || !box || !width || !height || !video.videoWidth || !video.videoHeight) return;

    const scale = Math.min(width / video.videoWidth, height / video.videoHeight);
    const imageWidth = scale * video.videoWidth;
    const imageHeight = scale * video.videoHeight;
    const [x, y, faceWidth, faceHeight] = box;
    const side = Math.min(imageWidth, imageHeight, Math.max(faceWidth * imageWidth, faceHeight * imageHeight));
    const left = Math.max(0, Math.min(imageWidth - side, (x + faceWidth / 2) * imageWidth - side / 2));
    const top = Math.max(0, Math.min(imageHeight - side, (y + faceHeight / 2) * imageHeight - side / 2));

    const context = faceBox.getContext("2d");
    context.strokeStyle = {present:"#30e588", recorded:"#30e588", reviewed:"#30e588", uncertain:"#ff5059"}[result];
    context.lineWidth = 4;
    context.shadowColor = "#000";
    context.shadowBlur = 3;
    context.strokeRect((width - imageWidth) / 2 + left, (height - imageHeight) / 2 + top, side, side);
  }
  const shownStudents = new Set();
  function showMatch(studentId, name, newlyPresent) {
    if (!matchBanner || (!newlyPresent && shownStudents.has(studentId))) return;
    shownStudents.add(studentId);
    $("#camera-match-name").textContent = name;
    $("#camera-match-label").textContent = newlyPresent ? "Attendance recorded" : "Already present";
    clearTimeout(matchTimer);
    matchBanner.hidden = false;
    matchBanner.classList.remove("camera-match-enter");
    // Restart the entrance animation when another student checks in.
    void matchBanner.offsetWidth;
    matchBanner.classList.add("camera-match-enter");
    matchTimer = setTimeout(() => { matchBanner.hidden = true; }, 4200);
  }
  let tick = 0;
  const snapshot = () => {
    if (video.readyState < 2) throw new Error("Wait for the camera preview.");
    return encodeFaceFrame(video, video.videoWidth, video.videoHeight, canvas);
  };
  function nextCameraFrame() {
    return new Promise(resolve => {
      const finish = ready => {
        cancelPendingFrame = undefined;
        resolve(ready);
      };
      if (typeof video.requestVideoFrameCallback === "function" &&
          typeof video.cancelVideoFrameCallback === "function") {
        const callback = video.requestVideoFrameCallback(() => finish(true));
        cancelPendingFrame = () => {
          video.cancelVideoFrameCallback(callback);
          finish(false);
        };
        return;
      }
      const currentTime = video.currentTime;
      let callback;
      const waitForChange = () => {
        if (video.readyState >= 2 && video.currentTime !== currentTime) finish(true);
        else callback = requestAnimationFrame(waitForChange);
      };
      callback = requestAnimationFrame(waitForChange);
      cancelPendingFrame = () => {
        cancelAnimationFrame(callback);
        finish(false);
      };
    });
  }

  stopCamera = () => {
    tick++;
    running = false;
    cancelPendingFrame?.();
    clearTimeout(matchTimer);
    clearTimeout(trackingTimer);
    trackedBox = recognitionColor = undefined;
    shownStudents.clear();
    if (matchBanner) matchBanner.hidden = true;
    cameraStream?.getTracks().forEach(track => track.stop());
    drawFaceBox(null);
    video.srcObject = null;
    video.hidden = true;
    start.disabled = false;
    stop.disabled = true;
    if (capture) capture.disabled = true;
    status.textContent = "Camera is off.";
  };
  const processFrame = async () => {
    if (!running) return;
    const expected = tick;
    if (capture) capture.disabled = true;
    let keepGoing = continuous;
    try {
      const first = snapshot();
      const frames = continuous ? [first] : [];
      if (continuous) {
        if (!await nextCameraFrame() || !running || expected !== tick) return;
        const second = snapshot();
        if (first === second) return;
        frames.push(second);
      }
      const message = await scan(continuous ? frames : first, () => running && expected === tick, showMatch, setRecognitionBox);
      if (running && expected === tick && message) status.textContent = message;
    } catch (error) {
      if (expected !== tick) return;
      if (error.status === 409 || error.status === 503) {
        keepGoing = false;
        stopCamera();
      }
      if (error.status !== 422 || !hasRecentMatch(performance.now())) status.textContent = error.message;
    } finally {
      if (running && expected === tick) {
        if (capture) capture.disabled = false;
        if (keepGoing) {
          nextCameraFrame().then(ready => {
            if (ready && running && expected === tick) processFrame();
          });
        }
      }
    }
  };
  start.onclick = async () => {
    const expected = ++tick;
    start.disabled = true;
    stop.disabled = false;
    try {
      if (!navigator.mediaDevices?.getUserMedia) throw new Error("Open the app on localhost or HTTPS to use the camera.");
      const stream = await navigator.mediaDevices.getUserMedia({video:{width:{ideal:800},height:{ideal:600}},audio:false});
      if (expected !== tick) { stream.getTracks().forEach(track => track.stop()); return; }
      cameraStream = stream;
      video.srcObject = stream;
      video.hidden = false;
      await video.play();
      if (expected !== tick) return;
      running = true;
      status.textContent = "Stand in front of the camera, one student at a time.";
      if (capture) capture.disabled = false;
      if (continuous) {
        trackFace(expected);
        processFrame();
      }
    } catch (error) {
      if (expected !== tick) return;
      stopCamera();
      status.textContent = error.message;
    }
  };
  stop.onclick = () => stopCamera();
  if (capture) capture.onclick = processFrame;
}

async function students(detail, query) {
  if (detail) {
    const {student, history, camera_enabled, face_enrolled} = await api("/students/" + detail);
    return {
      html: heading(student.name, student.id_code) +
        card("Student profile", `<form id="student-edit" class="inline">${input("Name","name","text",student.name)}
        ${input("Student ID","id_code","text",student.id_code)}${input("Email","email","email",student.email,false)}
        ${select("Status","active",[["1","Active"],["0","Inactive"]],student.active)}${button("Save changes")}</form>`) +
        (camera_enabled && student.active || face_enrolled ? card("Face enrollment", `
        <p>${face_enrolled ? "This student has an enrolled face template." : "This student has no face template."}</p>
        ${camera_enabled && student.active ? `<p>Confirm consent before submitting a face photo. Students can also check in with the teacher.</p>
        <label class="consent"><input type="checkbox" id="face-consent"> The student agreed to face check-in.</label>
        <form id="face-upload" class="inline">
          <label>Student photos (JPEG or PNG)<input name="photo" type="file" accept="image/jpeg,image/png" multiple required></label>
          ${button("Upload and enroll")}
        </form>
        <p>Add up to three photos of this student alone. Use one from the front and one each with the student turned slightly left and right. A new enrollment replaces the previous photos’ templates.</p>
        ${cameraControls("Capture and enroll")}` : ""}
        ${face_enrolled ? '<div><button id="face-remove" type="button">Remove face template</button></div>' : ""}`) : "") +
        card("Attendance history", table(["Date","Class","Status"], history.map(row => [e(row.day), e(row.class_name), pill(row.status)]))) +
        `<div class="actions">${link("Back to students","#students")}${link("Student report", "/api/reports/csv?student_id=" + student.id)}</div>`,
      bind() {
        async function enrollFace(frames) {
          if (!$("#face-consent")?.checked) throw new Error("Confirm the student's consent before enrolling.");
          await api("/students/" + detail + "/face", "POST", {frames,consent:true});
          toast("Face template saved."); render();
        }
        bindCamera(frame => enrollFace([frame]));
        bindForm("#face-upload", async form => {
          if (!$("#face-consent").checked) throw new Error("Confirm the student's consent before enrolling.");
          const photos = new FormData(form).getAll("photo");
          if (photos.length < 1 || photos.length > 3 ||
              photos.some(photo => !photo.size || !["image/jpeg", "image/png"].includes(photo.type))) {
            throw new Error("Choose one to three JPEG or PNG photos.");
          }
          if (photos.some(photo => photo.size > 12 * 1024 * 1024)) throw new Error("Choose photos under 12 MB each.");
          const canvas = document.createElement("canvas");
          const frames = [];
          for (const photo of photos) {
            let bitmap;
            try { bitmap = await createImageBitmap(photo); }
            catch { throw new Error("One of the photos could not be opened. Try another JPEG or PNG."); }
            try {
              frames.push(encodeFaceFrame(bitmap, bitmap.width, bitmap.height, canvas));
            } finally { bitmap.close(); }
          }
          await enrollFace(frames);
        });
        $("#face-remove")?.addEventListener("click", async () => {
          try { await api("/students/" + detail + "/face", "DELETE"); toast("Face template removed."); render(); }
          catch (error) { toast(error.message); }
        });
        bindForm("#student-edit", async form => {
        const values = data(form);
        await api("/students/" + detail, "PATCH", {...values, active: values.active === "1"});
        toast("Student updated."); render();
      }); },
    };
  }
  const [{items,total,page}, classes] = await Promise.all([api("/students?" + query), api("/classes")]);
  const current = Object.fromEntries(new URLSearchParams(query));
  const pageLink = value => "#students?" + params({...current,page:value});
  return {
    html: heading("Students", "Search, edit, and import your student directory.") +
      card("Directory", `<form id="student-filter" class="inline">${input("Search name or ID","q","search",current.q,false)}
      ${select("Class","class_id",[["","All classes"], ...options(classes.items)],current.class_id)}
      ${button("Apply filters")}${current.q || current.class_id ? link("Clear filters","#students") : ""}</form>` + table(["Student","ID","Email","Status"],items.map(row => [
        `<a href="#students/${row.id}">${e(row.name)}</a>`,e(row.id_code),e(row.email || "—"),pill(row.active ? "Active" : "Inactive"),
      ]), "No students match this search. Clear the filters or add a student below.") + `<div class="actions"><p>${total} students · Page ${page} of ${Math.max(1,Math.ceil(total/25))}</p>
      ${page > 1 ? link("Previous",pageLink(page-1)) : ""}${page*25 < total ? link("Next",pageLink(page+1)) : ""}</div>`) +
      `<div class="split">${card("Add a student", `<form class="form-stack" id="student-new">${input("Name","name")}${input("Student ID","id_code")}${input("Email","email","email","",false)}${button("Add student")}</form>`)}
      ${card("Import CSV", `<p>Use id_code, name, and an optional email column.</p><form id="student-import" class="form-stack"><label>CSV file<input name="file" type="file" accept=".csv,text/csv" required></label>${button("Import students")}</form>`)}</div>`,
    bind() {
      bindForm("#student-filter", form => { location.hash = "students?" + params(data(form)); });
      bindForm("#student-new", async form => { await api("/students","POST",data(form)); toast("Student added."); render(); });
      bindForm("#student-import", async form => {
        const file = new FormData(form).get("file");
        if (file.size > 1_000_000) throw new Error("Choose a CSV file smaller than 1 MB.");
        const result = await api("/students","POST",{students:csvStudents(await file.text())});
        toast(`Imported ${result.created} students.`); render();
      });
    },
  };
}

async function classes(detail, query) {
  const form = current => `<form id="class-form" class="inline">${input("Class name","name","text",current?.name)}
    ${input("Module","module","text",current?.module)}${button(current ? "Save class" : "Create class")}</form>`;
  if (!detail) {
    const {items} = await api("/classes");
    const classTable = rows => table(["Class","Module","Enrolled","Actions"], rows.map(row => [
      `<a href="#classes/${row.id}">${e(row.name)}</a>`, e(row.module), row.count,
      `<div class="actions class-actions">
        ${row.archived ? "" : link("Schedule session", "#sessions?class_id=" + row.id)}
        ${row.archived || row.session_count ?
          `<button type="button" data-class-action="${row.archived ? "restore" : "archive"}" data-class-id="${row.id}">${row.archived ? "Restore" : "Archive"}</button>` : ""}
        ${row.session_count ? "" : `<button class="danger-text" type="button" data-class-action="delete" data-class-id="${row.id}">Delete</button>`}
      </div>`,
    ]), "No classes match these filters.");

    return {
      html: heading("Classes","Manage modules, rosters, and teaching sessions.") +
        card("Your classes", `<div class="actions"><label>Search classes<input id="class-search" type="search" placeholder="Class or module"></label>
          ${select("Show","class-view",[["active","Active classes"],["archived","Archived classes"]])}</div>
          <div id="class-results">${classTable(items.filter(row => !row.archived))}</div>`) +
        card("Create a class",form()),
      bind() {
        const results = $("#class-results");
        function updateClasses() {
          const query = $("#class-search").value.trim().toLowerCase();
          const archived = $('[name="class-view"]').value === "archived";
          results.innerHTML = classTable(items.filter(row => Boolean(row.archived) === archived &&
            `${row.name} ${row.module}`.toLowerCase().includes(query)));
        }
        $("#class-search").addEventListener("input", updateClasses);
        $('[name="class-view"]').addEventListener("change", updateClasses);
        results.addEventListener("click", async event => {
          const control = event.target.closest("[data-class-action]");
          if (!control) return;
          const row = items.find(item => item.id === Number(control.dataset.classId));
          const action = control.dataset.classAction;
          if (action === "delete" && !window.confirm(`Delete "${row.name}"? Its class roster will be removed. Student profiles will be kept.`)) return;
          if (action === "archive" && !window.confirm(`Archive "${row.name}"? Its existing sessions and attendance will be kept.`)) return;
          control.disabled = true;
          try {
            if (action === "delete") {
              await api("/classes/" + row.id, "DELETE");
              items.splice(items.indexOf(row), 1);
              toast("Class deleted.");
            } else {
              await api("/classes/" + row.id, "PATCH", {archived:action === "archive"});
              row.archived = action === "archive";
              toast(row.archived ? "Class archived." : "Class restored.");
            }
            if (results.isConnected) {
              updateClasses();
              $("#class-search").focus();
            }
          } catch (error) {
            toast(error.message);
            control.disabled = false;
          }
        });
        bindForm("#class-form", async element => {
          const {id} = await api("/classes","POST",data(element));
          location.hash = "classes/" + id;
        });
      },
    };
  }
  const current = Object.fromEntries(new URLSearchParams(query));
  const [result, directory] = await Promise.all([api("/classes/" + detail),api("/students?" + query)]);
  const {class_data,students: enrolled} = result;
  const enrolledIds = new Set(enrolled.map(row => row.id));
  const candidates = directory.items.filter(row => !enrolledIds.has(row.id));
  const checkbox = (row, name) => `<input type="checkbox" name="${name}" value="${row.id}" aria-label="Select ${e(row.name)}">`;
  const list = (items, name) => table(["Select","Student","ID"],items.map(row => [checkbox(row,name),e(row.name),e(row.id_code)]));
  const pageHref = page => `#classes/${detail}?${params({...current,page})}`;
  return {
    html: `<div class="actions">${link("All classes","#classes")}</div>` +
      heading(class_data.name,class_data.module + " · " + enrolled.length + " enrolled") + card("Class details",form(class_data)) +
      `<div class="split">${card("Current roster", `<form id="unenroll"><label>Find an enrolled student<input id="class-roster-search" type="search"></label><div class="roster-list" id="class-roster-results">${list(enrolled,"id")}</div>${enrolled.length ? button("Remove selected") : ""}</form>`)}
      ${card("Enroll students", `<form id="enrollment-search" class="inline">${input("Search directory","q","search",current.q,false)}
      ${button("Search")}</form><form id="enroll">${list(candidates,"id")}${candidates.length ? button("Enroll selected") : ""}</form>
      <div class="actions"><p>Directory page ${directory.page} of ${Math.max(1, Math.ceil(directory.total / 25))}</p>${directory.page > 1 ? link("Previous",pageHref(directory.page-1)) : ""}
      ${directory.page*25 < directory.total ? link("Next",pageHref(directory.page+1)) : ""}</div>`)}</div>
      <div class="actions">${link("Class report","/api/reports/csv?class_id=" + detail)}</div>`,
    bind() {
      bindForm("#class-form", async element => { await api("/classes/" + detail,"PATCH",data(element)); toast("Class updated."); render(); });
      $("#class-roster-search").addEventListener("input", event => {
        const term = event.target.value.trim().toLowerCase();
        const selected = new Set(all("#class-roster-results input:checked").map(box => box.value));
        const filtered = enrolled.filter(row => `${row.name} ${row.id_code}`.toLowerCase().includes(term));
        $("#class-roster-results").innerHTML = filtered.length ? list(filtered,"id") : empty("No enrolled students match.");
        all("#class-roster-results input").forEach(box => { box.checked = selected.has(box.value); });
      });
      bindForm("#enrollment-search", element => { location.hash = `classes/${detail}?${params(data(element))}`; });
      for (const [selector, remove] of [["#enroll",false],["#unenroll",true]]) {
        bindForm(selector, async element => {
          const ids = new FormData(element).getAll("id").map(Number);
          if (!ids.length) throw new Error("Select one or more students.");
          await api(`/classes/${detail}/enrollment`,"POST",{ids,remove}); toast("Enrollment updated."); render();
        });
      }
    },
  };
}

async function sessions(_detail, query) {
  const [classes, sessions] = await Promise.all([api("/classes"),api("/sessions")]);
  const activeClasses = classes.items.filter(row => !row.archived);
  const requestedClass = new URLSearchParams(query).get("class_id");
  return {
    html: heading("Sessions","Schedule teaching sessions and open their attendance records.") +
      card("Create session", activeClasses.length ? `<form id="session-new" class="inline">
      ${select("Class","class_id",options(activeClasses),requestedClass)}${input("Date","day","date",today())}
      ${input("Starts at","start","time")}${input("Ends at","end","time")}${button("Create session")}</form>`
      : `<div class="actions">${link("Create a class first","#classes")}</div>`) + card("Session history",sessionBrowser(sessions.items)),
    bind() {
      bindSessionBrowser(sessions.items);
      bindForm("#session-new",async form => {
      const values = data(form);
      const {id} = await api("/sessions","POST",{...values,class_id:Number(values.class_id)});
      location.hash = "attendance/" + id;
    }); },
  };
}

async function attendance(detail) {
  if (!detail) {
    const {items} = await api("/sessions");
    return {
      html: heading("Attendance","Open a session to check students in or review their attendance.") +
        card("Available sessions", items.length ? sessionBrowser(items) : `<div class="actions">${link("Create a session","#sessions",true)}</div>`),
      bind() { bindSessionBrowser(items); },
    };
  }
  const {session,records,audit,camera_enabled} = await api("/sessions/" + detail);
  const transitions = {draft:["active","Start attendance"],active:["completed","Complete collection"],completed:["finalized","Finalize attendance"]};
  const transition = transitions[session.state];
  const displayRows = rows => table(["Select","Student","ID","Status","Method","Reviewed by","Updated (UTC)"],
    rows.map(row => [`<input type="checkbox" name="id" value="${row.student_id}" aria-label="Select ${e(row.name)}">`,
    e(row.name),e(row.id_code),pill(row.status),e(row.method || "—"),e(row.reviewer || "—"),e(row.updated || "—")]));
  const pendingCount = () => records.filter(row => row.status === "Pending review").length;
  const presentCount = () => records.filter(row => row.status === "Present" || row.status === "Late").length;
  const cameraActive = camera_enabled && session.state === "active";
  return {
    html: `<div class="actions">${link("All attendance sessions","#attendance")}</div>` +
      heading(session.class_name,`${session.module} · ${session.day} · ${session.start}–${session.end} · ${session.teacher}`) +
      `<div class="attendance-overview ${cameraActive ? "with-camera" : ""}">
        <section class="card attendance-summary">
          <div class="attendance-section-title"><h2>Session status</h2>${pill(session.state)}</div>
          <div class="attendance-totals">
            <div><strong>${records.length}</strong><span>On roster</span></div>
            <div><strong id="present-total">${presentCount()}</strong><span>Present or late</span></div>
            <div><strong id="pending-total">${pendingCount()}</strong><span>Pending review</span></div>
          </div>
          <div class="actions">
            ${transition ? `<button id="transition" class="primary">${transition[1]}</button>` : link("Export attendance", "/api/reports/csv?session_id=" + detail)}
            ${records.length ? '<a class="button" id="review-pending" href="#attendance-roster">Review pending</a>' : ""}
          </div>
        </section>
        ${cameraActive ? `<section class="card attendance-camera">
          <h2>Camera check-in</h2>
          <p>One student at a time. Look straight at the camera until check-in is confirmed.</p>
          ${cameraControls()}
        </section>` : ""}
      </div>` +
      (records.length ? `<section class="card" id="attendance-roster"><h2>Attendance roster</h2>
      <div class="actions roster-tools"><label>Search roster<input type="search" id="roster-search" placeholder="Name or student ID"></label>
      <label class="consent"><input type="checkbox" id="pending-only"> Pending only</label>
      <button id="select-roster" type="button">Select visible</button></div>
      <form id="attendance-form"><div id="roster">${displayRows(records)}</div><div class="actions">
      ${select("Status","status",(session.state === "finalized" ? statuses.slice(1) : statuses).map(status => [status,status]),"Present")}
      ${input("Correction reason","reason","text","",session.state === "finalized")}${button("Save selected")}</div></form></section>` : "") +
      card("Audit history",table(["When (UTC)","Teacher","Student","Previous","New","Reason"],audit.map(row => [
        e(row.at),e(row.actor_name),e(records.find(student => student.student_id === row.student_id)?.name || "—"),
        e(row.before),e(row.after),e(row.reason),
      ]))),
    bind() {
      $("#transition")?.addEventListener("click",async event => {
        const control = event.currentTarget;
        control.disabled = true;
        try { await api("/sessions/" + detail,"PATCH",{state:transition[0]}); toast("Session updated."); render(); }
        catch (error) { toast(error.message); control.disabled = false; }
      });
      function showRoster() {
        const query = $("#roster-search").value.trim().toLowerCase();
        const checked = new Set(all("#roster input:checked").map(box => box.value));
        const pendingOnly = $("#pending-only").checked;
        const visible = records.filter(row => (!pendingOnly || row.status === "Pending review") &&
          `${row.name} ${row.id_code}`.toLowerCase().includes(query));
        $("#roster").innerHTML = visible.length ? displayRows(visible) :
          '<p class="empty">No students match the current filters.</p>';
        all("#roster input").forEach(box => { box.checked = checked.has(box.value); });
      }
      $("#roster-search")?.addEventListener("input",showRoster);
      $("#pending-only")?.addEventListener("change",showRoster);
      $("#review-pending")?.addEventListener("click", event => {
        event.preventDefault();
        $("#pending-only").checked = true;
        $("#roster-search").value = "";
        showRoster();
        $("#roster-search").focus();
      });
      bindCamera(async (frames, stillRunning, showMatch, setRecognitionBox) => {
        const result = await api(`/sessions/${detail}/camera`, "POST", {frames});
        if (!stillRunning()) return "";
        if (!setRecognitionBox(result.box, result.result)) return "";
        if (result.result === "uncertain") return "No confident match. Try again or check in with the teacher.";
        if (result.result === "reviewed") return result.name + " already has a teacher-reviewed status.";
        showMatch(result.student_id, result.name, result.result === "present");
        if (result.result === "present") {
          const row = records.find(item => item.student_id === result.student_id);
          if (row) Object.assign(row,{status:"Present",method:"Camera check-in",updated:new Date().toISOString().slice(0,19).replace("T"," ")});
          $("#present-total").textContent = presentCount();
          $("#pending-total").textContent = pendingCount();
          showRoster();
          return result.name + " checked in.";
        }
        return result.name + " is already present.";
      }, frame => api(`/sessions/${detail}/camera/locate`, "POST", {frame}));
      $("#select-roster")?.addEventListener("click",() => {
        const boxes = all("#roster input");
        const checked = boxes.every(box => box.checked);
        boxes.forEach(box => { box.checked = !checked; });
      });
      bindForm("#attendance-form",async form => {
        const values = data(form);
        const ids = new FormData(form).getAll("id").map(Number);
        if (!ids.length) throw new Error("Select the students whose status you want to update.");
        await api(`/sessions/${detail}/records`,"PATCH",{ids,status:values.status,reason:values.reason});
        toast("Attendance saved."); render();
      });
    },
  };
}

const dates = current => input("From","from","date",current.from,false) + input("To","to","date",current.to,false);

async function analytics(_detail,query) {
  const {results} = await api("/analytics?" + query);
  const current = Object.fromEntries(new URLSearchParams(query));
  const grouped = new Map();
  for (const row of results) {
    if (!grouped.has(row.id)) grouped.set(row.id,{row,counts:{}});
    grouped.get(row.id).counts[row.status] = row.total;
  }
  const count = status => results.filter(row => row.status === status).reduce((total, row) => total + row.total, 0);
  const attended = count("Present") + count("Late");
  const measured = attended + count("Absent");
  const summary = [
    ["Sessions with records", grouped.size], ["Present or late", attended],
    ["Pending review", count("Pending review")],
    ["Attendance rate", measured ? Math.round(100 * attended / measured) + "%" : "—"],
  ];
  return {
    html: heading("Analytics","Attendance rate counts present and late students out of reviewed, non-excused records.") +
      `<div class="metrics">${summary.map(([label, value]) => `<div class="metric"><span>${e(label)}</span><strong>${e(value)}</strong></div>`).join("")}</div>` +
      card("Date range",`<form id="analytics-filter" class="inline">${dates(current)}${button("Apply dates")}${current.from || current.to ? link("Clear dates","#analytics") : ""}</form>`) +
      `<div class="split">${card("Attendance over time",rates(results,"day"))}${card("Attendance by class",rates(results,"class_name"))}
      ${card("Attendance by module",rates(results,"module"))}</div>` + card("Session comparison",table(
        ["Session","Date",...statuses],[...grouped.values()].map(({row,counts}) => [
          `<a href="#attendance/${row.id}">${e(row.class_name)}</a>`,e(row.day),...statuses.map(status => counts[status] || 0),
        ]))),
    bind() { bindForm("#analytics-filter",form => { location.hash = "analytics?" + params(data(form)); }); },
  };
}

async function reports(_detail,query) {
  const [classes,sessions] = await Promise.all([api("/classes"),api("/sessions")]);
  const current = Object.fromEntries(new URLSearchParams(query));
  const finalized = sessions.items.filter(row => row.state === "finalized");
  return {
    html: heading("Reports","Download attendance from finalized sessions.") +
      card("Report scope", `<form id="report-filter" class="inline">${dates(current)}
      ${select("Class","class_id",[["","Any class"],...options(classes.items)],current.class_id)}
      ${select("Session","session_id",[["","Any finalized session"],...options(finalized)],current.session_id)}
      ${button("Apply filters")}${query ? link("Clear filters","#reports") : ""}</form>`) +
      card("Choose a format", `<div class="report-formats">
      ${[["PDF","pdf","Ready to print or share."],["Excel","xlsx","Spreadsheet for editing and analysis."],["CSV","csv","Plain data for import into other tools."]].map(([label,kind,hint]) =>
        `<div class="report-format"><h3>${label}</h3><p>${hint}</p>${link("Download " + label,`/api/reports/${kind}?${params(current)}`)}</div>`).join("")}</div>`),
    bind() {
      const form = $("#report-filter");
      const classFilter = form.elements.class_id;
      const sessionFilter = form.elements.session_id;
      function updateSessions() {
        for (const option of sessionFilter.options) {
          const session = finalized.find(item => String(item.id) === option.value);
          option.hidden = option.disabled = Boolean(session && classFilter.value && String(session.class_id) !== classFilter.value);
        }
        if (sessionFilter.selectedOptions[0]?.disabled) sessionFilter.value = "";
      }
      classFilter.addEventListener("change", updateSessions);
      updateSessions();
      bindForm("#report-filter", element => {
        const {from, to} = data(element);
        if (from && to && from > to) throw new Error("The end date must be on or after the start date.");
        location.hash = "reports?" + params(data(element));
      });
    },
  };
}

async function settings() {
  return {
    html: heading("Settings","Manage your profile, password, and display preferences.") +
      `<div class="split">${card("Profile",`<form id="profile" class="form-stack">
        ${input("Display name","name","text",document.body.dataset.user)}${button("Save profile")}</form>`)}
      ${card("Password",`<form id="password-settings" class="form-stack">
        <label>Current password<input name="current_password" type="password" autocomplete="current-password" required></label>
        <label>New password<input name="password" type="password" autocomplete="new-password" minlength="12" required></label>
        <p>Use at least 12 characters.</p>${button("Change password")}</form>`)}</div>` +
      card("Appearance",`<div class="actions">${select("Theme","appearance",[["dark","Dark"],["light","Light"]],document.documentElement.dataset.theme)}</div>`),
    bind() {
      bindForm("#profile",async form => { await api("/profile","PATCH",data(form)); location.reload(); });
      bindForm("#password-settings",async form => {
        await api("/profile","PATCH",{name:document.body.dataset.user,...data(form)});
        form.reset();
        toast("Password changed.");
      });
      $('[name="appearance"]').addEventListener("change", event => applyTheme(event.target.value));
    },
  };
}

const pages = {dashboard,students,classes,sessions,attendance,analytics,reports,settings};

async function render() {
  stopCamera();
  stopCamera = () => {};
  const serial = ++generation;
  const [path, query = ""] = location.hash.slice(1).split("?");
  const [requested, detail] = path.split("/");
  const page = Object.hasOwn(pages,requested) ? requested : "dashboard";
  all("[data-page]").forEach(node => {
    if (node.dataset.page === page) node.setAttribute("aria-current","page");
    else node.removeAttribute("aria-current");
  });
  $(".shell").classList.remove("drawer");
  updateMenu();
  main.setAttribute("aria-busy","true");
  try {
    const result = await pages[page](/^\d+$/.test(detail || "") ? detail : undefined,query);
    if (serial !== generation) return;
    const route = [page, detail].join("/");
    const sketch = page !== "dashboard" && route !== renderedRoute
      && !matchMedia("(prefers-reduced-motion: reduce)").matches;
    main.classList.toggle("page-sketch", sketch);
    main.classList.toggle("is-sketching", sketch);
    main.innerHTML = result.html;
    if (sketch) addSketchPanels(main);
    renderedRoute = route;
    result.bind?.();
  } catch (error) {
    if (serial !== generation) return;
    main.classList.remove("page-sketch", "is-sketching");
    renderedRoute = undefined;
    main.innerHTML = heading("Unable to load page",error.message);
    if (error.message.includes("authorized")) location.reload();
  } finally {
    if (serial === generation) main.removeAttribute("aria-busy");
  }
}

function updateMenu() {
  const mobile = matchMedia("(max-width:700px)").matches;
  const shell = $(".shell");
  $("#menu")?.setAttribute("aria-expanded",String(mobile ? shell.classList.contains("drawer") : !shell.classList.contains("collapsed")));
}

document.documentElement.dataset.theme = localStorage.getItem("campus-theme") || "dark";
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  localStorage.setItem("campus-theme", theme);
  const setting = $('[name="appearance"]');
  if (setting) setting.value = theme;
}

$("#theme")?.addEventListener("click", () => {
  applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
});
$("#menu")?.addEventListener("click", () => {
  $(".shell").classList.toggle(matchMedia("(max-width:700px)").matches ? "drawer" : "collapsed");
  updateMenu();
});
$("#logout")?.addEventListener("click",async () => {
  try { await api("/logout","POST"); location.reload(); }
  catch (error) { toast(error.message); }
});
$("#signin-eye")?.addEventListener("click", event => {
  const control = event.currentTarget;
  const password = $("#signin-password");
  const visible = password.type === "password";
  password.type = visible ? "text" : "password";
  control.setAttribute("aria-pressed", String(visible));
});
bindForm("#login",async form => {
  $("#login-error").textContent = "";
  await api("/login","POST",data(form));
  location.reload();
},
  message => { $("#login-error").textContent = message; });
window.addEventListener("pagehide", () => stopCamera());
if (main) {
  window.addEventListener("hashchange",render);
  window.addEventListener("resize",updateMenu);
  render();
}
