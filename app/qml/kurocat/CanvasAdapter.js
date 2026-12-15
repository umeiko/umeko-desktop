.import "Engine.js" as Source

function make(context) {
    // HTML Canvas accepts a centre, radii and rotation. Qt's ellipse takes a bounds rectangle.
    function ellipse(x, y, rx, ry, angle, start, end, anticlockwise) {
        context.save()
        context.translate(x, y)
        context.rotate(angle)
        context.scale(rx, ry)
        context.arc(0, 0, 1, start, end, !!anticlockwise)
        context.restore()
    }
    const adapter = new Proxy(context, {
        get(target, property) {
            if (property === "ellipse") return ellipse
            const value = target[property]
            return typeof value === "function" ? value.bind(target) : value
        },
        set(target, property, value) {
            target[property] = value
            return true
        }
    })
    const surface = {width: 336, height: 352, clientWidth: 336, clientHeight: 352,
                     getContext: function() { return adapter }}
    const engine = new Source.Kuro.KuroCatEngine(surface, {embedded: true})
    engine.showKeyBubbles = false
    return engine
}
