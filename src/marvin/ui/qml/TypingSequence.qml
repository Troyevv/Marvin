import QtQuick

// An ephemeral reading cursor for this popup. MCP revisions remain complete in storage.
QtObject {
    id: sequence
    required property string messageKey
    required property var blocks
    required property bool effect
    required property bool presented
    required property int speed
    property bool resumed: false
    property string currentKey: ""
    property var entries: []
    property int activeIndex: 0
    property int tick: 0
    property bool scheduled: false
    readonly property bool pending: effect && !!messageKey && (scheduled || activeIndex < entries.length)
    property double lastTime: 0

    function schedule() {
        if (!messageKey && !currentKey) return;
        scheduled = true;
        Qt.callLater(reconcile);
    }
    onMessageKeyChanged: schedule()
    onBlocksChanged: schedule()
    onEffectChanged: {
        schedule();
        if (!effect) reconcile();
    }
    Component.onCompleted: schedule()

    function reconcile() {
        if (!scheduled) return;
        const fresh = currentKey !== messageKey;
        const previous = fresh ? [] : entries;
        currentKey = messageKey;
        const done = !effect || (fresh && resumed);
        const next = [];
        // Match within the original Rich Response block. Replacing one Markdown
        // block can insert a paragraph and shift every later visual delegate.
        const groups = new Map();
        if (messageKey) for (const data of blocks) {
            const group = data.sourceIndex || 0;
            const kind = data.type;
            const html = data.highlight ?? data.html;
            const signature = html ?? JSON.stringify(data);
            next.push({group, kind, signature, html, shown:0});
        }
        for (const old of previous) {
            if (!groups.has(old.group)) groups.set(old.group, []);
            groups.get(old.group).push(old);
        }
        // Reserve exact matches before considering edits in the remaining slots.
        for (const entry of next) {
            const group = groups.get(entry.group) || [];
            const index = group.findIndex(e => e.kind === entry.kind && e.signature === entry.signature);
            if (index >= 0) entry.prior = group.splice(index, 1)[0];
        }
        for (const entry of next) {
            const group = groups.get(entry.group) || [];
            const same = entry.prior;
            const old = same || group.shift();
            if (same) {
                entry.text = same.text; entry.ends = same.ends; entry.limit = same.limit; entry.shown = same.shown;
            } else if (entry.html !== undefined) {
                const txt = panel.typingText(entry.html);
                entry.text = txt.text; entry.ends = txt.ends;
                entry.limit = entry.ends.length;
                if (old?.ends && old.kind === entry.kind) {
                    let count = 0, from = 0;
                    while (count < Math.min(entry.limit, Math.floor(old.shown)) &&
                           entry.ends[count] === old.ends[count] &&
                           entry.text.slice(from, entry.ends[count]) === old.text.slice(from, old.ends[count])) {
                        from = entry.ends[count++];
                    }
                    // An edit inside already visible text is applied in place. Replaying its
                    // unchanged suffix would make the paragraph disappear under the reader.
                    entry.shown = count < Math.floor(old.shown) ? entry.limit : count;
                }
            } else {
                entry.limit = 1;
            }
            delete entry.prior;
            if (done) entry.shown = entry.limit;
        }
        entries = next;
        activeIndex = 0;
        advanceCursor();
        scheduled = false;
        tick++;
    }
    function advanceCursor() {
        while (activeIndex < entries.length && entries[activeIndex].shown >= entries[activeIndex].limit) activeIndex++;
    }
    function revealAll() {
        reconcile();
        for (const entry of entries) entry.shown = entry.limit;
        activeIndex = entries.length;
        tick++;
    }
    function advance(seconds) {
        while (seconds > 0 && activeIndex < entries.length) {
            const e = entries[activeIndex];
            const rate = e.ends ? speed : 5;
            const step = Math.min(e.limit - e.shown, seconds * rate);
            e.shown = Math.min(e.limit, e.shown + step);
            seconds -= step / rate;
            if (e.limit - e.shown > .00001) break;
            e.shown = e.limit;
            advanceCursor();
        }
        tick++;
    }
    readonly property Timer clock: Timer {
        interval: 32; repeat: true
        running: sequence.presented && sequence.pending && !sequence.scheduled
        onRunningChanged: sequence.lastTime = Date.now()
        onTriggered: {
            const now = Date.now();
            sequence.advance(Math.min(.1, Math.max(0, now - sequence.lastTime) / 1000));
            sequence.lastTime = now;
        }
    }
}
