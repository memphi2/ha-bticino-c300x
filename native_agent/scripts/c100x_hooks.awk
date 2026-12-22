# c100x_display.sh checks the exact pages before this transform and hands in
# the line numbers that belong to them: hooks_at and step_at.
function include(path, line) {
    while ((getline line < path) > 0) {
        gsub(/@RELEASE@/, release, line)
        gsub(/@PORT@/, port, line)
        print line
    }
    close(path)
}
FNR == hooks_at {
    print
    include(hooks "/" mode ".inc")
    inserted++
    next
}
mode == "main" && FNR == step_at {
    indent = $0
    sub(/[^ ].*$/, "", indent)
    rest = substr($0, length(indent) + 1)
    print indent "if (pageName === \"c100x\") {"
    print indent "    if (c100xHost && !c100xHost.blocked) mainStackView.goToPage(c100xPage, imageUrl)"
    print indent "} else " rest
    navigation++
    next
}
mode == "menu" && FNR == step_at {
    print
    print "            root.syncC100xMenu()"
    navigation++
    next
}
{ print }
END { if (inserted != 1 || navigation != 1) exit 1 }
