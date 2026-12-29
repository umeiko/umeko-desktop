.pragma library

// Keep the original local URLs for hit testing and pack metadata. Only the
// image cache needs to distinguish successive installations at the same path.
function source(state, url) {
    if (!url) return ""
    return state.imageRevision ? url + "?revision=" + state.imageRevision : url
}
