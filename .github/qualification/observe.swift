
// CI-only observations. Never print identifiers, paths, filenames or unconstrained labels.
extension MediaKitUITests {
  @MainActor
  private func observe(_ app: XCUIApplication, _ phase: String) {
    let names = [
      "Cancel": "cancel", "Close": "close", "Save": "save", "Done": "done",
      "On My iPhone": "local", "iCloud Drive": "cloud", "Browse": "browse",
      "Locations": "locations", "Downloads": "downloads", "New Folder": "newFolder",
      "More": "more", "Back": "back", "Save JPEG": "saveJPEG", "Save to Files": "export",
      "MediaKit": "app", "Search": "search", "Recents": "recents", "Add": "add",
      "Documents": "documents", "Move": "move", "Save As": "saveAs", "Replace": "replace",
    ]
    func category(_ value: String) -> String { names[value] ?? (value.isEmpty ? "empty" : "other") }
    let local = app.navigationBars["On My iPhone"].exists
    print("MKAX \(phase) localBar=\(local) keyboards=\(app.keyboards.count) alerts=\(app.alerts.count) sheets=\(app.sheets.count) endAX")
    let actions = NSPredicate(format: "label IN %@", ["Cancel", "Close", "Save"] as NSArray)
    let visible = NSPredicate(format: "label IN %@", Array(names.keys) as NSArray)
    let groups: [(String, XCUIElementQuery)] = [
      ("bars", app.navigationBars), ("navButtons", app.navigationBars.buttons),
      ("navText", app.navigationBars.staticTexts.matching(visible)),
      ("tools", app.toolbars.buttons.matching(actions)), ("buttons", app.buttons.matching(visible)),
      ("localText", app.staticTexts.matching(NSPredicate(format: "label == %@", "On My iPhone"))),
      ("saveLookup", app.buttons.matching(identifier: "Save")),
    ]
    for (group, query) in groups {
      let elements = query.allElementsBoundByIndex
      var flags = [String]()
      for node in elements.prefix(12) where node.exists {
        let label = category(node.label)
        let id = category(node.identifier)
        let rect = node.frame
        let place = rect.isEmpty ? "zero" : (rect.midY < app.frame.midY ? "top" : "bottom")
        flags.append("\(label).\(id).\(node.isEnabled ? "enabled" : "disabled").\(node.isHittable ? "hit" : "miss").\(place)")
      }
      print("MKAX \(phase) \(group)=\(elements.count) \(flags.joined(separator: ",")) endAX")
    }
  }
}
