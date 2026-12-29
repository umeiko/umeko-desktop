import QtQml.Models

// Replacing a numeric Repeater model destroys every delegate. Only store
// identities here: content (including deferred results) stays bound to the
// original activity. A fixed slot avoids rebinding neighbours during a splice.
ListModel {
    required property var keys
    onKeysChanged: reconcile()

    function reconcile() {
        if (count > keys.length) remove(keys.length, count - keys.length)
        for (let i = 0; i < keys.length; ++i) {
            if (i < count && get(i).slotKey === keys[i]) continue
            if (i < count) remove(i)
            insert(i, {slot: i, slotKey: keys[i]})
        }
    }
}
