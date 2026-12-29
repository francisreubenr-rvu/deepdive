import Security
import LocalAuthentication
import AppKit
import WebKit
import UniformTypeIdentifiers
import PDFKit

// The same paper, ink and blue as the page (DESIGN.md).
private enum FieldPalette {
    static let paper=NSColor(srgbRed:0xF5/255,green:0xF1/255,blue:0xE8/255,alpha:1)
    static let ink=NSColor(srgbRed:0x1F/255,green:0x21/255,blue:0x24/255,alpha:1)
    static let muted=NSColor(srgbRed:0x55/255,green:0x56/255,blue:0x5A/255,alpha:1)
    static let blue=NSColor(srgbRed:0x2B/255,green:0x5C/255,blue:0x94/255,alpha:1)
    static func text(_ size:CGFloat,bold:Bool=false)->NSFont {NSFont(name:bold ? "AvenirNext-DemiBold":"AvenirNext-Regular",size:size) ?? .systemFont(ofSize:size,weight:bold ? .semibold:.regular)}
    // New York, the system serif, for section headings.
    static func heading(_ size:CGFloat)->NSFont {
        let base=NSFont.systemFont(ofSize:size,weight:.semibold)
        return base.fontDescriptor.withDesign(.serif).flatMap{NSFont(descriptor:$0,size:size)} ?? base
    }
}
struct Policy {
    let port: Int
    func local(_ u: URL?) -> Bool {
        guard let u else { return false }
        return u.scheme == "http" && u.host == "127.0.0.1" && u.port == port && port > 0 && u.user == nil && u.password == nil
    }
    func external(_ u: URL) -> Bool {
        guard ["https", "http"].contains(u.scheme?.lowercased() ?? ""), let host = u.host, !host.isEmpty,
              u.user == nil, u.password == nil else { return false }
        // Opening a public source is deliberate, but never hand loopback links to an external app.
        return !["localhost", "::1", "[::1]"].contains(host.lowercased()) && !host.hasPrefix("127.")
    }
    func exportName(_ u: URL) -> String? {
        guard local(u), u.query == nil, u.fragment == nil else { return nil }
        if URLComponents(url:u,resolvingAgainstBaseURL:false)?.percentEncodedPath==u.path, u.path.range(of:#"^/api/playbooks/[a-f0-9]{32}/skill/[0-9]{1,2}[.]zip$"#,options:.regularExpression) != nil {
            let version=String(u.deletingPathExtension().lastPathComponent)
            return "deepdive-playbook-"+String(u.pathComponents[3].prefix(8))+"-v"+version+".zip"
        }
        if u.path == "/api/change-reports/presentation.pptx" {return "deepdive-source-changes.pptx"}
        if u.path == "/api/example" { return "deepdive-example.json" }
        if u.path == "/api/example.md" { return "deepdive-example.md" }
        guard u.path.range(of: #"^/api/runs/[0-9a-f]{32}/(dossier[.](md|json)|presentation[.]pptx)$"#, options: .regularExpression) != nil else { return nil }
        return "deepdive-" + String(u.pathComponents[3].prefix(8)) + "." + u.pathExtension
    }
}
final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) { completionHandler(nil) }
}
final class ReadyReader {
    var buffer = Data()
    let queue = DispatchQueue(label:"deepdive.readiness")
    func push(_ data: Data, report: @escaping (Int)->Void) {
        queue.async {
            self.buffer.append(data)
            while let eol = self.buffer.firstIndex(of:10) {
                let line = String(decoding:self.buffer[..<eol], as: UTF8.self)
                self.buffer.removeSubrange(...eol)
                guard line.hasPrefix("FIELDWORK_READY "), let p = Int(line.dropFirst(16)), p > 0 && p < 65536 else { continue }
                DispatchQueue.main.async { report(p) }
            }
            if self.buffer.count > 4096 { self.buffer.removeAll() }
        }
    }
}

// The raw value names the Keychain item, so groq and tavily keep the keys that earlier versions saved.
private enum StoredKey: String, CaseIterable { case groq, deepseek, openai, anthropic, gemini, openrouter, tavily
    var label:String {
        switch self {
        case .groq: return "Groq"
        case .deepseek: return "DeepSeek"
        case .openai: return "OpenAI"
        case .anthropic: return "Anthropic"
        case .gemini: return "Gemini"
        case .openrouter: return "OpenRouter"
        case .tavily: return "Tavily"
        }
    }
    var environmentName:String {rawValue.uppercased()+"_API_KEY"}
    var keyPage:String {
        switch self {
        case .groq: return "https://console.groq.com/keys"
        case .deepseek: return "https://platform.deepseek.com/api_keys"
        case .openai: return "https://platform.openai.com/api-keys"
        case .anthropic: return "https://platform.claude.com/settings/keys"
        case .gemini: return "https://aistudio.google.com/apikey"
        case .openrouter: return "https://openrouter.ai/settings/keys"
        case .tavily: return "https://app.tavily.com/"
        }
    }
}
private enum SettingsStore {
    static let defaultKey = "researchDefaultProvider"
    static let secondary = "deepdive"
    #if FIELDWORK_SMOKE
    // Build-time isolation; release uses a single service+account, fixtures cannot touch either
    // the production defaults domain or any real Keychain item.
    static var sandboxSecrets: [StoredKey:String] = [:]
    static var selected:String {"deepdive"}
    static func choose(_ choice:String) {}
    static func readForLaunch(_ kind:StoredKey = .groq) -> String? {sandboxSecrets[kind]}
    static func status(_ kind:StoredKey = .groq)->OSStatus {sandboxSecrets[kind]==nil ? errSecItemNotFound:errSecSuccess}
    static func store(_ raw:String,_ kind:StoredKey = .groq)->OSStatus {sandboxSecrets[kind]=raw;return errSecSuccess}
    static func remove(_ kind:StoredKey = .groq)->OSStatus {sandboxSecrets[kind]=nil;return errSecSuccess}
    #else
    static var selected:String {"deepdive"}
    static func choose(_ choice:String) {}
    static func query(_ kind:StoredKey)->[CFString:Any] {[
        kSecClass:kSecClassGenericPassword,
        kSecAttrService:"in.francisreuben.deepdive."+kind.rawValue,
        kSecAttrAccount:kind.rawValue+"-api-key",
        kSecAttrSynchronizable:false
    ]}
    static func status(_ kind:StoredKey = .groq)->OSStatus {
        var q=query(kind); q[kSecMatchLimit]=kSecMatchLimitOne
        let context=LAContext();context.interactionNotAllowed=true
        q[kSecReturnAttributes]=true;q[kSecUseAuthenticationContext]=context
        var attributes:CFTypeRef?
        return SecItemCopyMatching(q as CFDictionary,&attributes)
    }
    static func readForLaunch(_ kind:StoredKey = .groq)->String? {
        // Non-interactive lookup: if macOS refuses access, never fill the UI with a cached key or prompt on launch.
        let context=LAContext();context.interactionNotAllowed=true
        var q=query(kind);q[kSecMatchLimit]=kSecMatchLimitOne;q[kSecReturnData]=true;q[kSecUseAuthenticationContext]=context
        var result:CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary,&result)==errSecSuccess, let bytes=result as? Data else {return nil}
        return String(data:bytes,encoding:.utf8)
    }
    static func store(_ raw:String,_ kind:StoredKey = .groq)->OSStatus {
        let data=Data(raw.utf8)
        var q=query(kind); q[kSecValueData]=data; q[kSecAttrLabel]="DeepDive · "+kind.label+" API key"
        let added=SecItemAdd(q as CFDictionary,nil)
        if added==errSecDuplicateItem {
            return SecItemUpdate(query(kind) as CFDictionary,[kSecValueData:data] as CFDictionary)
        }
        return added
    }
    static func remove(_ kind:StoredKey = .groq)->OSStatus {
        let result=SecItemDelete(query(kind) as CFDictionary)
        return result==errSecItemNotFound ? errSecSuccess:result
    }
    #endif
}

/// Share the production renderer with the isolated native acceptance probe; no browser, credentials,
/// native links, app data directory or network access is available in this worker.
private let reportPDFMaxBytes=48*1024*1024
private let reportPDFMaxHTML=2_400_000
private func boundedPrintInfo(defaultPaper:Bool)->NSPrintInfo {
    let info=NSPrintInfo.shared.copy() as! NSPrintInfo
    if defaultPaper || info.paperSize.width<100 || info.paperSize.height<100 {info.paperSize=NSSize(width:595.28,height:841.89);info.orientation = .portrait}
    if defaultPaper {info.topMargin=34;info.bottomMargin=36;info.leftMargin=39;info.rightMargin=39}
    info.horizontalPagination = .fit;info.verticalPagination = .automatic;info.isHorizontallyCentered=false;info.isVerticallyCentered=false
    if !info.scalingFactor.isFinite || info.scalingFactor<=0 || defaultPaper {info.scalingFactor=1}
    return info
}
private final class PDFWorker:NSObject,WKNavigationDelegate {
    var win:NSWindow!,web:WKWebView!,operation:NSPrintOperation?
    var started=false,parts:[String]=[],current=0
    var wd:URL!
    func start(){
        let fm=FileManager.default;wd=URL(fileURLWithPath:fm.currentDirectoryPath,isDirectory:true).resolvingSymlinksInPath()
        let temp=fm.temporaryDirectory.resolvingSymlinksInPath(),source=wd.appendingPathComponent("snapshot.json"),target=wd.appendingPathComponent("draft.pdf")
        guard wd.lastPathComponent.hasPrefix("DeepDive-PDF-"),wd.deletingLastPathComponent().path==temp.path,
              let attr=try? fm.attributesOfItem(atPath:wd.path), (attr[.ownerAccountID] as? NSNumber)?.uint32Value==getuid(),
              ((attr[.posixPermissions] as? NSNumber)?.intValue ?? 0)&0o777==0o700,
              let attrs=try? fm.attributesOfItem(atPath:source.path),attrs[.type] as? FileAttributeType == .typeRegular,
              let n=attrs[.size] as? NSNumber,n.intValue<=reportPDFMaxHTML*2,!fm.fileExists(atPath:target.path),
              let data=try? Data(contentsOf:source),let input=try? JSONDecoder().decode([String].self,from:data),!input.isEmpty,input.count<=6,input.reduce(0,{$0+$1.utf8.count})<=reportPDFMaxHTML else {exit(20)}
        // Defense in depth even if the app exits unexpectedly: the worker is never a long-lived service.
        DispatchQueue.global(qos:.utility).asyncAfter(deadline:.now()+95){_exit(27)}
        var fileLimit=rlimit(rlim_cur:rlim_t(reportPDFMaxBytes),rlim_max:rlim_t(reportPDFMaxBytes))
        guard setrlimit(RLIMIT_FSIZE,&fileLimit)==0 else{exit(28)}
        parts=input;let config=WKWebViewConfiguration();config.websiteDataStore=WKWebsiteDataStore.nonPersistent();config.defaultWebpagePreferences.allowsContentJavaScript=false
        win=NSWindow(contentRect:NSRect(x:0,y:0,width:722,height:900),styleMask:[.borderless],backing:.buffered,defer:false)
        win.isReleasedWhenClosed=false;web=WKWebView(frame:win.contentView!.bounds,configuration:config);web.navigationDelegate=self;win.contentView=web;renderPart()
    }
    func renderPart(){
        started=false
        let csp="<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'; img-src data:; script-src 'none'; connect-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'\">"
        web.loadHTMLString("<!doctype html>"+csp+parts[current],baseURL:nil)
    }
    func webView(_ view:WKWebView,decidePolicyFor action:WKNavigationAction,decisionHandler:@escaping(WKNavigationActionPolicy)->Void){decisionHandler((action.request.url?.scheme=="about" && action.navigationType == .other) ? .allow:.cancel)}
    func webView(_ view:WKWebView,didFail navigation:WKNavigation!,withError err:Error){exit(21)}
    func webView(_ view:WKWebView,didFailProvisionalNavigation navigation:WKNavigation!,withError err:Error){exit(22)}
    func webViewWebContentProcessDidTerminate(_ webView:WKWebView){exit(23)}
    func webView(_ view:WKWebView,didFinish navigation:WKNavigation!){
        guard !started else{return};started=true
        DispatchQueue.main.async {
            let info=boundedPrintInfo(defaultPaper:true);info.jobDisposition = .save
            info.dictionary()[NSPrintInfo.AttributeKey.jobSavingURL]=self.wd.appendingPathComponent("part-\(self.current).pdf")
            let op=view.printOperation(with:info);op.jobTitle="DeepDive report";op.showsPrintPanel=false;op.showsProgressPanel=false
            self.operation=op;op.runModal(for:self.win,delegate:self,didRun:#selector(self.done(_:ok:context:)),contextInfo:nil)
        }
    }
    @objc func done(_ op:NSPrintOperation,ok:Bool,context:UnsafeMutableRawPointer?){
        guard ok else{exit(24)}
        operation=nil;current+=1
        if current<parts.count {DispatchQueue.main.async{self.renderPart()};return}
        // WebKit can orphan the first scenario banner on the final factual page. Printing each part
        // independently and then joining complete vector pages keeps factual pages structurally intact.
        let out=PDFDocument();var bytes=0;var inputs:[PDFDocument]=[]
        for i in 0..<parts.count {
            let url=wd.appendingPathComponent("part-\(i).pdf")
            guard let attrs=try? FileManager.default.attributesOfItem(atPath:url.path),let n=attrs[.size] as? NSNumber else{exit(25)}
            bytes+=n.intValue;guard bytes<=reportPDFMaxBytes,let doc=PDFDocument(url:url),doc.pageCount>0,doc.pageCount+out.pageCount<=200 else{exit(25)};inputs.append(doc)
            for j in 0..<doc.pageCount {guard let page=doc.page(at:j) else{exit(25)};out.insert(page,at:out.pageCount)}
        }
        let dest=wd.appendingPathComponent("draft.pdf");guard withExtendedLifetime(inputs,{out.write(to:dest)}) else{exit(26)};exit(0)
    }
}

private final class ReportPDFSaver {
    var busy=false
    private var process:Process?,timer:Timer?,folder:URL?,progress:NSAlert?,closed=false
    /// The caller checks this URL is the app's loopback report; no script bridge can choose a path.
    func offer(web:WKWebView,window:NSWindow,initialDirectory:URL?=nil,name:String="DeepDive report.pdf",completion:@escaping(Bool,String)->Void){
        guard !busy else{completion(false,"A PDF export is already in progress.");return};busy=true;closed=false
        web.evaluateJavaScript("window.DeepDiveGuesstimatePrint?.nativeSnapshot(true)"){value,error in
            guard error==nil,let html=value as? [String],!html.isEmpty,html.count<=6,html.reduce(0,{$0+$1.utf8.count})<=reportPDFMaxHTML else{self.busy=false;completion(false,"Open a report before saving a PDF, or reduce a report that is larger than the safe snapshot limit.");return}
            let panel=NSSavePanel();panel.title="Save DeepDive report as PDF";panel.allowedContentTypes=[.pdf];panel.canCreateDirectories=true;panel.nameFieldStringValue=name
            if let url=initialDirectory{panel.directoryURL=url}
            panel.beginSheetModal(for:window){choice in
                guard choice == .OK,let target=panel.url,target.isFileURL,target.pathExtension.lowercased()=="pdf" else{self.busy=false;completion(false,"");return}
                self.renderApproved(html:html,target:target,window:window,completion:completion)
            }
        }
    }
    /// Always render to a new private directory. A crash, cancellation, invalid PDF, size/time bound
    /// or destination that changed during rendering leaves the user-selected file untouched.
    private func renderApproved(html:[String],target:URL,window:NSWindow,completion:@escaping(Bool,String)->Void){
        let fm=FileManager.default,dir=fm.temporaryDirectory.appendingPathComponent("DeepDive-PDF-"+UUID().uuidString,isDirectory:true)
        let src=dir.appendingPathComponent("snapshot.json"),out=dir.appendingPathComponent("draft.pdf"),prior=(try? fm.attributesOfItem(atPath:target.path))
        guard prior==nil || prior?[.type] as? FileAttributeType == .typeRegular else{busy=false;completion(false,"Choose a regular destination PDF, not a linked or special file.");return}
        let p=Process();p.executableURL=Bundle.main.executableURL;p.arguments=["--deepdive-pdf-worker"];p.currentDirectoryURL=dir
        p.environment=["HOME":NSHomeDirectory(),"TMPDIR":fm.temporaryDirectory.path,"PATH":"/usr/bin:/bin"]
        p.standardOutput=FileHandle.nullDevice;p.standardError=FileHandle.nullDevice;p.standardInput=FileHandle.nullDevice
        do{try fm.createDirectory(at:dir,withIntermediateDirectories:false,attributes:[.posixPermissions:0o700]);try JSONEncoder().encode(html).write(to:src,options:.atomic)}
        catch{try? fm.removeItem(at:dir);busy=false;completion(false,"Could not prepare the private PDF snapshot.");return}
        var failure=""
        let a=NSAlert();a.messageText="Preparing report PDF";a.informativeText="Rendering the captured report locally. Your destination file is unchanged until verification finishes.";a.addButton(withTitle:"Cancel")
        let spin=NSProgressIndicator();spin.isIndeterminate=true;spin.style = .bar;spin.frame=NSRect(x:0,y:0,width:260,height:16);spin.startAnimation(nil);a.accessoryView=spin
        self.process=p;self.folder=dir;self.progress=a
        let start=Date()
        p.terminationHandler={proc in DispatchQueue.main.async{
            if self.closed{return};self.timer?.invalidate();self.timer=nil
            if let alert=self.progress,let win=alert.window.sheetParent{win.endSheet(alert.window,returnCode:.stop)};self.progress=nil
            defer{try? fm.removeItem(at:dir);self.process=nil;self.folder=nil;self.busy=false}
            let meta=try? fm.attributesOfItem(atPath:out.path),bytes=(meta?[.size] as? NSNumber)?.intValue ?? 0
            guard failure.isEmpty,proc.terminationStatus==0,bytes>0,bytes<=reportPDFMaxBytes,let pdf=PDFDocument(url:out),pdf.pageCount>0,pdf.pageCount<=200 else{completion(false,failure.isEmpty ? "The native PDF renderer could not complete a bounded report. No file was saved.":failure);return}
            let now=try? fm.attributesOfItem(atPath:target.path)
            if (prior==nil && now != nil) || (prior != nil && (now==nil || (prior?[.systemFileNumber] as? NSNumber) != (now?[.systemFileNumber] as? NSNumber) || (prior?[.modificationDate] as? Date) != (now?[.modificationDate] as? Date))) {completion(false,"The selected file changed during rendering. Choose the destination again.");return}
            do{let data=try Data(contentsOf:out,options:.mappedIfSafe);try data.write(to:target,options:.atomic);completion(true,"")}catch{completion(false,"The verified PDF could not be saved to this destination.")}
        }}
        do{try p.run()}catch{try? fm.removeItem(at:dir);self.folder=nil;self.process=nil;self.progress=nil;busy=false;completion(false,"The local PDF renderer could not be launched.");return}
        let timer=Timer(timeInterval:0.25,repeats:true){_ in
            let files=(try? fm.contentsOfDirectory(at:dir,includingPropertiesForKeys:[.fileSizeKey])) ?? [];let pdfSizes=files.filter{$0.pathExtension=="pdf"}.map{(try? $0.resourceValues(forKeys:[.fileSizeKey]).fileSize) ?? 0}
            if p.isRunning && ((pdfSizes.max() ?? 0)>reportPDFMaxBytes || pdfSizes.reduce(0,+)>2*reportPDFMaxBytes || Date().timeIntervalSince(start)>90){failure="PDF resource limit reached. Choose a smaller report. No file was saved.";Darwin.kill(p.processIdentifier,SIGKILL)}
        };self.timer=timer;RunLoop.main.add(timer,forMode:.common)
        a.beginSheetModal(for:window){resp in if resp == .alertFirstButtonReturn && p.isRunning {failure="PDF export cancelled. No file was saved.";Darwin.kill(p.processIdentifier,SIGKILL)}}
    }
    func shutdown(){closed=true;timer?.invalidate();if let p=process,p.isRunning{Darwin.kill(p.processIdentifier,SIGKILL);p.waitUntilExit()};if let dir=folder{try? FileManager.default.removeItem(at:dir)}}
}

final class Shell: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    var window: NSWindow!
    var web: WKWebView!
    private let pdfSaver=ReportPDFSaver()
    var status: NSTextField!
    var prefsWindow:NSWindow?
    private var prefsKeys:[StoredKey:NSSecureTextField]=[:]
    private var prefsKeyStatus:[StoredKey:NSTextField]=[:]
    // Each provider is one row; its field and buttons are shown on demand.
    private var prefsDetail:[StoredKey:NSStackView]=[:]
    private var prefsToggle:[StoredKey:NSButton]=[:]
    var prefsStatus:NSTextField?
    var prefsGuide:NSTextField?
    var currentDefault="deepdive"
    private var launchedKeys:Set<StoredKey>=[]
    // Saved or removed since launch: the engine does not see it until DeepDive is reopened.
    private var changedKeys:Set<StoredKey>=[]
    private var prefsReopen:NSButton?
    var detectedPython:String?
    var backendPaths:[String]=[]
    let guideLinks=["https://www.python.org/downloads/macos/","https://opencode.ai/docs/","https://opencode.ai/docs/"]
    var child: Process?
    var out: Pipe?
    var port = 0
    var finishing = false
    var startupTimeout: DispatchWorkItem?
    var policy: Policy { Policy(port:port) }
    lazy var session: URLSession = {
        let c = URLSessionConfiguration.ephemeral
        c.httpShouldSetCookies = false
        c.timeoutIntervalForResource = 30
        c.connectionProxyDictionary = [:]
        return URLSession(configuration:c, delegate:NoRedirect(), delegateQueue:nil)
    }()

    var signalSources:[DispatchSourceSignal]=[]
    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        // A raw SIGTERM, SIGINT or SIGHUP must take the Cocoa quit path, or the engine is orphaned.
        signalSources=[SIGTERM,SIGINT,SIGHUP].map { sig in
            signal(sig,SIG_IGN)
            let s=DispatchSource.makeSignalSource(signal:sig,queue:.main)
            s.setEventHandler { NSApp.terminate(nil) }
            s.resume()
            return s
        }
        let menu = NSMenu()
        func submenu(_ title: String, _ items: [(String, Selector, String, AnyObject?)]) {
            let base = NSMenuItem(); menu.addItem(base)
            let sub = NSMenu(title:title); base.submenu = sub
            for (name, action, key, target) in items {
                let item = NSMenuItem(title:name, action:action, keyEquivalent:key); item.target = target; sub.addItem(item)
            }
        }
        submenu("DeepDive",[("About DeepDive",#selector(NSApplication.orderFrontStandardAboutPanel(_:)),"",NSApp),
                              ("Settings…",#selector(openSettings),",",self),
                              ("Quit DeepDive",#selector(NSApplication.terminate(_:)),"q",NSApp)])
        submenu("File",[("Save Report as PDF…",#selector(saveReportPDF),"",self),("Print Report…",#selector(printPage),"p",self),("Close Window",#selector(NSWindow.performClose(_:)),"w",nil)])
        submenu("Edit",[("Undo",Selector(("undo:")),"z",nil),("Cut",#selector(NSText.cut(_:)),"x",nil),("Copy",#selector(NSText.copy(_:)),"c",nil),("Paste",#selector(NSText.paste(_:)),"v",nil),("Select All",#selector(NSText.selectAll(_:)),"a",nil)])
        NSApp.mainMenu = menu
        window = NSWindow(contentRect:NSRect(x:0,y:0,width:1160,height:760), styleMask:[.titled,.closable,.resizable,.miniaturizable],backing:.buffered,defer:false)
        window.backgroundColor=FieldPalette.paper;window.titlebarAppearsTransparent=true
        window.title = "DeepDive"; window.minSize = NSSize(width:420,height:350); window.center()
        window.appearance = NSAppearance(named:.aqua); window.isReleasedWhenClosed = false; window.delegate = self
        let content = NSView(); window.contentView = content
        let conf = WKWebViewConfiguration()
        conf.websiteDataStore = .nonPersistent()
        conf.userContentController.add(self,name:"native")
        // JavaScript-generated .click() can look like .linkActivated to WebKit. Only a trusted DOM
        // event in an isolated world may launch a browser or present a save panel; ordinary page
        // scripts cannot call this bridge, and cannot supply a fake trusted event.
        let linkWorld=WKContentWorld.world(name:"DeepDiveTrustedLinks")
        conf.userContentController.add(self,contentWorld:linkWorld,name:"fieldworkLink")
        let trustedLinks = #"""
        (() => {
          const route = event => {
            const savePDF = event.composedPath().find(node => node instanceof HTMLButtonElement && node.hasAttribute('data-deepdive-save-pdf'));
            if(savePDF){event.preventDefault();event.stopImmediatePropagation();if(event.isTrusted && event.button===0)window.webkit.messageHandlers.fieldworkLink.postMessage({action:'savePDF'});return}
            const target = event.composedPath().find(node => node instanceof HTMLAnchorElement && node.hasAttribute('href'));
            if (!target) return;
            let u; try {u = new URL(target.href)} catch {return}
            const exp = u.origin === location.origin && !u.search && !u.hash && (/^\/api\/playbooks\/[a-f0-9]{32}\/skill\/[0-9]{1,2}\.zip$/.test(u.pathname) || /^\/api\/example(?:\.md)?$/.test(u.pathname) || /^\/api\/runs\/[a-f0-9]{32}\/(dossier\.(md|json)|presentation\.pptx)$/.test(u.pathname) || u.pathname === "/api/change-reports/presentation.pptx");
            const settings = u.origin === location.origin && u.pathname === '/settings' && !u.search && !u.hash;
            if (u.origin === location.origin && !exp && !settings) return;
            event.preventDefault(); event.stopImmediatePropagation();
            if (event.isTrusted && event.button <= 1)
              window.webkit.messageHandlers.fieldworkLink.postMessage({url:u.href});
          }
          window.addEventListener('click', route, true);
          window.addEventListener('auxclick', route, true);
        })();
        """#
        conf.userContentController.addUserScript(WKUserScript(source:trustedLinks,injectionTime:.atDocumentStart,forMainFrameOnly:true,in:linkWorld))
        web = WKWebView(frame:.zero, configuration:conf); web.navigationDelegate=self; web.uiDelegate=self
        web.translatesAutoresizingMaskIntoConstraints=false; content.addSubview(web)
        NSLayoutConstraint.activate([web.topAnchor.constraint(equalTo:content.topAnchor),web.leftAnchor.constraint(equalTo:content.leftAnchor),web.rightAnchor.constraint(equalTo:content.rightAnchor),web.bottomAnchor.constraint(equalTo:content.bottomAnchor)])
        status = NSTextField(wrappingLabelWithString:"Opening your research workspace…")
        status.alignment = .center; status.font = FieldPalette.text(17); status.textColor = FieldPalette.muted
        status.translatesAutoresizingMaskIntoConstraints=false; content.addSubview(status)
        NSLayoutConstraint.activate([status.centerXAnchor.constraint(equalTo:content.centerXAnchor),status.centerYAnchor.constraint(equalTo:content.centerYAnchor),status.widthAnchor.constraint(lessThanOrEqualTo:content.widthAnchor,multiplier:0.8)])
        window.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps:true)
        start()
    }
    func show(_ text: String) { web.isHidden = true; status.isHidden=false; status.stringValue=text }
    func start() {
        guard let backend = Bundle.main.resourceURL?.appendingPathComponent("backend"),
              FileManager.default.fileExists(atPath:backend.appendingPathComponent("workbench.py").path) else {
            show("DeepDive’s research engine is missing. Reinstall DeepDive from the disk image."); return
        }
        currentDefault=SettingsStore.selected
        let home=FileManager.default.homeDirectoryForCurrentUser.path
        backendPaths=["/opt/homebrew/bin","/usr/local/bin",home+"/.local/bin",home+"/.opencode/bin","/usr/bin","/bin","/usr/sbin","/sbin"]
        let runtime=Bundle.main.resourceURL!.appendingPathComponent("Runtime/bin/python3").path
        let needsBundled=Bundle.main.object(forInfoDictionaryKey:"DeepDiveBundledRuntime") as? Bool == true
        if needsBundled && !FileManager.default.isExecutableFile(atPath:runtime) {show("The included research runtime is missing. Reinstall DeepDive from its disk image.");return}
        let candidates = needsBundled ? [runtime] : [runtime,"/opt/homebrew/bin/python3","/usr/local/bin/python3","/Library/Frameworks/Python.framework/Versions/Current/bin/python3","/usr/bin/python3"]
        var interpreter: String?
        for path in candidates where FileManager.default.isExecutableFile(atPath:path) {
            // The system's Python shim can trigger a toolchain installer. Don't use it without developer tools.
            if path == "/usr/bin/python3" && !FileManager.default.fileExists(atPath:"/Library/Developer/CommandLineTools/usr/bin/python3") && !FileManager.default.fileExists(atPath:"/Applications/Xcode.app/Contents/Developer/usr/bin/python3") { continue }
            let probe=Process(); probe.executableURL=URL(fileURLWithPath:path); probe.arguments=["-I","-B","-c","import sys; raise SystemExit(sys.version_info < (3,10))"]
            probe.standardOutput=FileHandle.nullDevice; probe.standardError=FileHandle.nullDevice
            do { try probe.run(); probe.waitUntilExit(); if probe.terminationStatus==0 { interpreter=path; break } } catch {}
        }
        // A damaged bundled interpreter must not silently switch trust boundaries to a host Python.
        if FileManager.default.fileExists(atPath:runtime) && interpreter != runtime {
            show("DeepDive’s bundled runtime could not start. Reinstall this build for your Mac’s architecture.");return
        }
        detectedPython=interpreter
        guard let interpreter else { show("DeepDive needs Python 3.10 or newer. Install Python from python.org or Homebrew, then reopen the app. No research has started."); return }
        let p=Process(), pipe=Pipe(), reader=ReadyReader()
        var path=[(interpreter as NSString).deletingLastPathComponent]+backendPaths
        // No shell, login scripts, DYLD overrides, or arbitrary PYTHONPATH.
        path=path.enumerated().filter { !path.prefix($0.offset).contains($0.element) }.map { $0.element }
        var env=ProcessInfo.processInfo.environment.filter { ["USER","LOGNAME","TMPDIR","LANG","LC_ALL","LC_CTYPE"].contains($0.key) }
        env["HOME"]=home; env["PATH"]=path.joined(separator:":"); env["PYTHONNOUSERSITE"]="1"; env["PYTHONDONTWRITEBYTECODE"]="1"
        backendPaths=path
        if FileManager.default.isReadableFile(atPath:"/etc/ssl/cert.pem") {env["SSL_CERT_FILE"]="/etc/ssl/cert.pem"}
        env["DEEPDIVE_DEFAULT_PROVIDER"]=currentDefault
        env["DEEPDIVE_EXIT_WITH_PARENT"]="1"
        #if !FIELDWORK_SMOKE
        for kind in StoredKey.allCases {
            if let value=SettingsStore.readForLaunch(kind),!value.isEmpty {env[kind.environmentName]=value}
        }
        #endif
        launchedKeys=Set(StoredKey.allCases.filter{env[$0.environmentName] != nil})
        env["DEEPDIVE_DATA_DIR"]=home+"/Library/Application Support/DeepDive"
        #if FIELDWORK_SMOKE
        guard let smokeDir=ProcessInfo.processInfo.environment["FIELDWORK_SMOKE_DIR"] else { show("Missing smoke test folder."); return }
        env["DEEPDIVE_DATA_DIR"]=smokeDir
        #endif
        p.executableURL=URL(fileURLWithPath:interpreter)
        p.currentDirectoryURL=backend
        p.arguments=["-B","-u",backend.appendingPathComponent("workbench.py").path,"--port","0","--no-migrate"]
        p.environment=env; p.standardOutput=pipe; p.standardError=FileHandle.nullDevice; p.standardInput=FileHandle.nullDevice
        out=pipe; child=p
        pipe.fileHandleForReading.readabilityHandler = { [weak self] h in
            let d=h.availableData
            if d.isEmpty { h.readabilityHandler=nil; return }
            reader.push(d) { [weak self] port in self?.ready(port) }
        }
        p.terminationHandler={ [weak self] _ in DispatchQueue.main.async { self?.ended() } }
        do { try p.run() } catch { child=nil; show("DeepDive could not start its local engine. Check the Python installation and reopen the app."); return }
        let timeout=DispatchWorkItem { [weak self] in
            guard let self, self.port==0, !self.finishing else { return }
            self.show("The local engine did not start in time. If an optional background check is active, let it finish or pause the helper, then reopen DeepDive. Other processes have not been stopped."); if p.isRunning { p.terminate() }
        }
        startupTimeout=timeout; DispatchQueue.main.asyncAfter(deadline:.now()+40,execute:timeout)
    }
    func settingsCaption(_ value:String,size:CGFloat=13,bold:Bool=false)->NSTextField {
        let f=NSTextField(wrappingLabelWithString:value)
        f.font=bold && size>=17 ? FieldPalette.heading(size):FieldPalette.text(size,bold:bold)
        f.textColor=bold ? FieldPalette.ink:FieldPalette.muted
        f.maximumNumberOfLines=0
        f.setContentCompressionResistancePriority(.required,for:.vertical)
        f.setContentHuggingPriority(.defaultLow,for:.horizontal)
        return f
    }
    func guideButton(_ name:String, _ index:Int)->NSButton {
        let b=NSButton(title:name,target:self,action:#selector(openGuide(_:)))
        b.tag=index; b.bezelStyle = .rounded; b.controlSize = .small; return b
    }
    @objc func openGuide(_ sender:NSButton) {
        guard guideLinks.indices.contains(sender.tag),let u=URL(string:guideLinks[sender.tag]) else{return}
        NSWorkspace.shared.open(u)
    }
    func refreshSecretStatus() {
        var reopen = !changedKeys.isEmpty
        for kind in StoredKey.allCases {
            let saved:String
            let found=SettingsStore.status(kind)
            switch found {
            case errSecSuccess: saved="Key saved"
            case errSecItemNotFound: saved="No key"
            default: saved="Keychain unavailable. Unlock the login keychain and try again."
            }
            if found==errSecSuccess && (changedKeys.contains(kind) || !launchedKeys.contains(kind)) {
                prefsKeyStatus[kind]?.stringValue="Key saved. Reopen DeepDive to use it";reopen=true
            } else {prefsKeyStatus[kind]?.stringValue=saved+(launchedKeys.contains(kind) ? ", in use, not tested":"")}
            if prefsDetail[kind]?.isHidden==true {prefsToggle[kind]?.title=found==errSecSuccess ? "Change":"Add key"}
        }
        prefsReopen?.isHidden = !reopen
    }
    func dependencyReport()->String {
        let bundled = Bundle.main.resourceURL!.appendingPathComponent("OpenCode/opencode").path
        let opc = FileManager.default.isExecutableFile(atPath:bundled) || backendPaths.contains{FileManager.default.isExecutableFile(atPath:($0 as NSString).appendingPathComponent("opencode"))}
        return "Python runtime included. OpenCode: " + (opc ? "ready" : "not installed; free workers unavailable. Use the official OpenCode guide.")
    }
    // A pasted key that is not saved yet is never thrown away without asking.
    func windowShouldClose(_ sender:NSWindow)->Bool {
        let unsaved=unsavedKeys()
        guard sender === prefsWindow, !unsaved.isEmpty else{return true}
        // After saving, the window stays open so that Reopen DeepDive now is seen.
        askUnsaved(unsaved){[weak self] choice in if choice == .alertSecondButtonReturn {self?.prefsWindow?.close()}}
        return false
    }
    private func unsavedKeys()->[StoredKey] {
        StoredKey.allCases.filter{!(prefsKeys[$0]?.stringValue.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty ?? true)}
    }
    /// Applies the answer (Save keys, Discard, Cancel). True when none of these fields is left unsaved.
    private func settle(_ kinds:[StoredKey],_ choice:NSApplication.ModalResponse)->Bool {
        if choice == .alertFirstButtonReturn {
            if kinds.count==1 {save(kinds[0])} else {saveSettings()}
        } else if choice == .alertSecondButtonReturn {kinds.forEach{prefsKeys[$0]?.stringValue=""}}
        let left=unsavedKeys()
        return !kinds.contains{left.contains($0)}
    }
    private func askUnsaved(_ kinds:[StoredKey],then done:@escaping(NSApplication.ModalResponse)->Void) {
        guard let w=prefsWindow,w.attachedSheet==nil else{return}
        let a=NSAlert();a.messageText="Save the pasted "+kinds.map{$0.label}.joined(separator:", ")+(kinds.count==1 ? " key?":" keys?")
        a.informativeText="Nothing is saved yet. Discard removes what you pasted."
        a.addButton(withTitle:"Save keys");a.addButton(withTitle:"Discard");a.addButton(withTitle:"Cancel")
        a.beginSheetModal(for:w){[weak self] choice in
            guard let self,self.settle(kinds,choice) else{return}
            done(choice)
        }
    }
    @objc func confirmReopen() {
        let unsaved=unsavedKeys()
        if !unsaved.isEmpty {askUnsaved(unsaved){_ in};return}
        guard let w=prefsWindow,w.attachedSheet==nil else{return}
        let a=NSAlert();a.messageText="Reopen DeepDive now?";a.informativeText="Any research that is running will stop. Choose Cancel to let it finish first."
        a.addButton(withTitle:"Cancel");a.addButton(withTitle:"Reopen")
        a.beginSheetModal(for:w){[weak self] choice in if choice == .alertSecondButtonReturn {self?.reopen()}}
    }
    private func reopen() {
        // A small shell outlives the app, waits for it to exit, then opens it again.
        let p=Process();p.executableURL=URL(fileURLWithPath:"/bin/sh")
        p.arguments=["-c","while kill -0 \"$1\" 2>/dev/null; do sleep 0.2; done; exec /usr/bin/open \"$2\"","sh",String(getpid()),Bundle.main.bundlePath]
        do {try p.run()} catch {prefsStatus?.stringValue="DeepDive could not reopen itself. Quit it and open it again.";return}
        DispatchQueue.main.async {NSApp.terminate(nil)}
    }
    func windowWillClose(_ notification:Notification) {
        if let closed=notification.object as? NSWindow, closed === prefsWindow {
            prefsKeys.values.forEach{$0.stringValue=""};prefsKeys=[:];prefsKeyStatus=[:];prefsDetail=[:];prefsToggle=[:];prefsStatus=nil;prefsGuide=nil;prefsReopen=nil;prefsWindow=nil
        }
    }
    @objc func openSettings() {
        if let w=prefsWindow { w.makeKeyAndOrderFront(nil);refreshSecretStatus();prefsGuide?.stringValue=dependencyReport();return }
        let w=NSWindow(contentRect:NSRect(x:0,y:0,width:600,height:654),styleMask:[.titled,.closable,.resizable],backing:.buffered,defer:false)
        w.backgroundColor=FieldPalette.paper;w.titlebarAppearsTransparent=true;
        w.title="DeepDive Settings"; w.minSize=NSSize(width:470,height:360);w.isReleasedWhenClosed=false;w.delegate=self;w.appearance=NSAppearance(named:.aqua);w.center()
        let sc=NSScrollView();sc.drawsBackground=false;sc.hasVerticalScroller=true;sc.autohidesScrollers=true;w.contentView=sc
        let stack=NSStackView();stack.orientation = .vertical; stack.alignment = .leading;stack.spacing=11
        stack.edgeInsets=NSEdgeInsets(top:20,left:24,bottom:20,right:24)
        // A flipped document view pins the top edge when the window is short; the keyboard and mouse can scroll through the rest.
        class Flipped:NSView {override var isFlipped:Bool {true}}
        let doc=Flipped();sc.documentView=doc;doc.translatesAutoresizingMaskIntoConstraints=false
        stack.translatesAutoresizingMaskIntoConstraints=false;doc.addSubview(stack)
        NSLayoutConstraint.activate([doc.topAnchor.constraint(equalTo:sc.contentView.topAnchor),doc.leadingAnchor.constraint(equalTo:sc.contentView.leadingAnchor),doc.widthAnchor.constraint(equalTo:sc.contentView.widthAnchor),stack.leadingAnchor.constraint(equalTo:doc.leadingAnchor),stack.trailingAnchor.constraint(equalTo:doc.trailingAnchor),stack.topAnchor.constraint(equalTo:doc.topAnchor),stack.bottomAnchor.constraint(equalTo:doc.bottomAnchor)])
        func add(_ v:NSView,full:Bool=false) {stack.addArrangedSubview(v);if full {v.widthAnchor.constraint(equalTo:stack.widthAnchor,constant:-48).isActive=true}}
        func spacer(){let l=NSBox();l.boxType = .separator;add(l,full:true)}
        func row(_ items:[NSView])->NSStackView{let bar=NSStackView(views:items);bar.orientation = .horizontal;bar.spacing=7;return bar}
        add(settingsCaption("Provider keys",size:20,bold:true))
        add(settingsCaption("Add a key for any one provider, then reopen DeepDive. Keys for Groq, Gemini and the others are billed or limited by that provider. With more than one, set the order and models in Workspace, Providers."),full:true)
        for (index,kind) in StoredKey.allCases.enumerated() {
            spacer()
            if kind == .tavily {
                add(settingsCaption("Web search (optional)",size:17,bold:true))
                add(settingsCaption("Web search uses Tavily when its key is saved, otherwise the search of a DeepSeek, OpenRouter, OpenAI or Anthropic key."),full:true)
            }
            let name=settingsCaption(kind.label,size:15,bold:true)
            name.widthAnchor.constraint(equalToConstant:140).isActive=true
            let state=settingsCaption("");prefsKeyStatus[kind]=state
            state.setContentCompressionResistancePriority(.defaultLow,for:.horizontal)
            let toggle=NSButton(title:"Add key",target:self,action:#selector(toggleKey(_:)));toggle.bezelStyle = .rounded;toggle.tag=index
            toggle.setAccessibilityLabel("Add or change the "+kind.label+" key");prefsToggle[kind]=toggle
            // Trailing gravity keeps every Add key button on the right edge, however long the state text is.
            let line=row([name,state]);line.addView(toggle,in:.trailing);add(line,full:true)
            let field=NSSecureTextField();field.placeholderString="Paste your "+kind.label+" API key";field.setAccessibilityLabel("New "+kind.label+" API key");field.cell?.usesSingleLineMode=true;field.font = .monospacedSystemFont(ofSize:13,weight:.regular);prefsKeys[kind]=field
            let save=NSButton(title:"Save "+kind.label+" key",target:self,action:#selector(saveOneKey(_:)));save.bezelStyle = .rounded;save.tag=index
            let remove=NSButton(title:"Remove key…",target:self,action:#selector(removeKey(_:)));remove.bezelStyle = .rounded;remove.tag=index;remove.hasDestructiveAction=true
            remove.setAccessibilityLabel("Remove the "+kind.label+" key")
            let page=NSButton(title:kind.label+" key page",target:self,action:#selector(openKeyPage(_:)));page.bezelStyle = .rounded;page.tag=index
            let detail=NSStackView(views:[field,row([save,remove,page])]);detail.orientation = .vertical;detail.alignment = .leading;detail.spacing=8
            prefsDetail[kind]=detail;add(detail,full:true)
            field.widthAnchor.constraint(equalTo:detail.widthAnchor).isActive=true
            // The first field is open while no key is saved, so there is somewhere to paste at once.
            detail.isHidden = !(index==0 && StoredKey.allCases.allSatisfy{SettingsStore.status($0)==errSecItemNotFound})
            if !detail.isHidden {toggle.title="Hide"}
        }
        spacer()
        add(settingsCaption("On this Mac",size:17,bold:true))
        let deps=settingsCaption(dependencyReport());prefsGuide=deps;add(deps,full:true)
        add(settingsCaption("Free OpenCode models are off unless you turn them on in Workspace, Providers. Some of them may keep what you send and use it to improve the model. Do not enter anything confidential in a research request."),full:true)
        add(row([guideButton("Python ↗",0),guideButton("OpenCode v2 ↗",2)]))
        spacer()
        let note=settingsCaption("Keys are stored only in this Mac’s Keychain and never shown again. Saving sends no request and never interrupts a running job.");prefsStatus=note;add(note,full:true)
        let reopenButton=NSButton(title:"Reopen DeepDive now",target:self,action:#selector(confirmReopen));reopenButton.bezelStyle = .rounded;prefsReopen=reopenButton;add(reopenButton)
        let save=NSButton(title:"Save all entered keys",target:self,action:#selector(saveSettings));save.bezelStyle = .rounded; save.bezelColor=FieldPalette.ink;save.keyEquivalent="\r";add(save)
        refreshSecretStatus()
        prefsWindow=w;w.makeKeyAndOrderFront(nil)
        if prefsDetail[.groq]?.isHidden==false {w.makeFirstResponder(prefsKeys[.groq])}
    }
    private func validKey(_ raw:String)->Bool {raw.utf8.count<=512 && raw.utf8.allSatisfy({$0>=33 && $0<=126})}
    @objc func saveSettings() {
        let entered=StoredKey.allCases.compactMap { kind -> (NSSecureTextField,StoredKey,String)? in
            guard let field=prefsKeys[kind] else{return nil}
            let raw=field.stringValue.trimmingCharacters(in:.whitespacesAndNewlines)
            return raw.isEmpty ? nil:(field,kind,raw)
        }
        // Every field is checked before any is stored.
        if let bad=entered.first(where:{!validKey($0.2)}) {prefsStatus?.stringValue="Enter a valid "+bad.1.label+" key without spaces. No keys changed.";return}
        for (field,kind,raw) in entered {
            guard SettingsStore.store(raw,kind)==errSecSuccess else {
                prefsStatus?.stringValue="Could not save "+kind.label+". Previously saved keys remain saved. Unlock Keychain and retry.";refreshSecretStatus();return
            }
            field.stringValue="";changedKeys.insert(kind)
        }
        refreshSecretStatus();prefsStatus?.stringValue="Keys saved on this Mac. Reopen DeepDive to use them. No request was sent."
        if !entered.isEmpty {showReopen()}
    }
    private func showReopen() {
        guard let b=prefsReopen else{return}
        b.superview?.layoutSubtreeIfNeeded();b.scrollToVisible(b.bounds)
    }
    @objc func toggleKey(_ sender:NSButton) {
        let kind=StoredKey.allCases[sender.tag]
        guard let detail=prefsDetail[kind] else{return}
        detail.isHidden.toggle()
        if detail.isHidden {
            // A closed row never keeps an unsaved key that "Save all" would then store unseen.
            if unsavedKeys().contains(kind) {
                detail.isHidden=false
                askUnsaved([kind]){[weak self] _ in detail.isHidden=true;self?.refreshSecretStatus()}
            } else {prefsKeys[kind]?.stringValue="";refreshSecretStatus()}
        } else {sender.title="Hide";prefsWindow?.makeFirstResponder(prefsKeys[kind])}
    }
    @objc func saveOneKey(_ sender:NSButton) {save(StoredKey.allCases[sender.tag])}
    private func save(_ kind:StoredKey) {
        guard let field=prefsKeys[kind] else{return}
        let raw=field.stringValue.trimmingCharacters(in:.whitespacesAndNewlines)
        guard !raw.isEmpty,validKey(raw) else{prefsKeyStatus[kind]?.stringValue="Enter one new "+kind.label+" key without spaces. Your saved key is unchanged.";return}
        guard SettingsStore.store(raw,kind)==errSecSuccess else{prefsKeyStatus[kind]?.stringValue="The key was not saved. Unlock the login keychain and try again.";return}
        field.stringValue="";changedKeys.insert(kind);refreshSecretStatus()
        prefsStatus?.stringValue=kind.label+" key saved on this Mac. Reopen DeepDive to use it. No request was sent.";showReopen()
    }
    @objc func openKeyPage(_ sender:NSButton) {
        if let u=URL(string:StoredKey.allCases[sender.tag].keyPage) {NSWorkspace.shared.open(u)}
    }
    @objc func removeKey(_ sender:NSButton) {
        let kind=StoredKey.allCases[sender.tag]
        guard let w=prefsWindow else{return}
        let a=NSAlert();a.messageText="Remove DeepDive’s "+kind.label+" key?";a.informativeText="This removes only this provider’s DeepDive Keychain entry. Quit after current jobs finish to stop using it. The key is not revoked at the provider."
        a.addButton(withTitle:"Cancel");let remove=a.addButton(withTitle:"Remove key");remove.hasDestructiveAction=true
        a.beginSheetModal(for:w){[weak self] choice in
            guard let self,choice == .alertSecondButtonReturn else{return}
            guard SettingsStore.remove(kind)==errSecSuccess else {self.prefsKeyStatus[kind]?.stringValue="Keychain could not remove this key. Unlock the login keychain and try again.";return}
            self.prefsKeys[kind]?.stringValue="";self.changedKeys.insert(kind)
            self.refreshSecretStatus()
            self.prefsKeyStatus[kind]?.stringValue="Saved key removed. Reopen DeepDive to stop using it."
        }
    }
    func ready(_ newPort:Int) {
        guard !finishing, port==0, child?.isRunning==true else {return}
        startupTimeout?.cancel(); port=newPort
        web.load(URLRequest(url:URL(string:"http://127.0.0.1:\(newPort)/")!))
    }
    func ended() {
        startupTimeout?.cancel()
        out?.fileHandleForReading.readabilityHandler=nil
        port=0
        if !finishing { show("The local engine stopped. If another DeepDive window or the optional background helper owns this workspace, let it finish or pause the helper before reopening. No other process was stopped. Your saved work stays on this Mac.") }
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender:NSApplication)->Bool {true}
    func applicationShouldTerminate(_ sender:NSApplication)->NSApplication.TerminateReply {
        let unsaved=unsavedKeys()
        if !unsaved.isEmpty {
            prefsWindow?.makeKeyAndOrderFront(nil)
            askUnsaved(unsaved){_ in NSApp.terminate(nil)}
            return .terminateCancel
        }
        pdfSaver.shutdown()
        guard let p=child,p.isRunning else {return .terminateNow}
        finishing=true
        // Do not rely on a GCD main-queue callback during AppKit's termination-modal runloop:
        // it can leave a window alive after the engine exits for a quit initiated in a main callback.
        p.terminate()
        let deadline=ProcessInfo.processInfo.systemUptime+4
        while p.isRunning && ProcessInfo.processInfo.systemUptime<deadline { usleep(25_000) }
        if p.isRunning { Darwin.kill(p.processIdentifier,SIGKILL) }
        return .terminateNow
    }
    #if FIELDWORK_SMOKE
    var smokeEvents:[String]=[]
    func smokeSettings()->Bool {
        guard let command=NSApp.mainMenu?.items.first?.submenu?.item(withTitle:"Settings…"),command.keyEquivalent=="," else{return false}
        openSettings()
        guard let panel=prefsWindow,let groq=prefsKeys[.groq],let tavily=prefsKeys[.tavily],let doc=(panel.contentView as? NSScrollView)?.documentView else{return false}
        panel.contentView?.layoutSubtreeIfNeeded()
        func saved(_ kind:StoredKey)->String? {SettingsStore.readForLaunch(kind)}
        let openClean=prefsKeys.count==StoredKey.allCases.count && StoredKey.allCases.allSatisfy({prefsKeys[$0]?.stringValue=="" && saved($0)==nil})
            && currentDefault=="deepdive" && doc.frame.height>300 && groq.bounds.width>120
        // One key saved from its own button leaves the others alone.
        tavily.stringValue="test-only-tavily";save(.tavily)
        let savedOne=tavily.stringValue.isEmpty && saved(.tavily)=="test-only-tavily" && saved(.groq)==nil
        tavily.stringValue="bad value";save(.tavily)
        let rejectedOne=saved(.tavily)=="test-only-tavily"
        // Every field is checked before any is stored.
        groq.stringValue="test-only-groq";tavily.stringValue="bad value";saveSettings()
        let rejectedBoth=saved(.groq)==nil && saved(.tavily)=="test-only-tavily"
        tavily.stringValue="test-only-tavily-2";saveSettings()
        let savedBoth=groq.stringValue.isEmpty && tavily.stringValue.isEmpty && saved(.groq)=="test-only-groq" && saved(.tavily)=="test-only-tavily-2"
        // A reopened window never shows a stored key, and saving it blank keeps them all.
        panel.close();openSettings()
        let cleanReopen=StoredKey.allCases.allSatisfy({prefsKeys[$0]?.stringValue==""})
        saveSettings()
        let blankPreserved=saved(.groq)=="test-only-groq" && saved(.tavily)=="test-only-tavily-2"
        let removedOne=SettingsStore.remove(.groq)==errSecSuccess && SettingsStore.status(.groq)==errSecItemNotFound && saved(.tavily)=="test-only-tavily-2"
        let removedBoth=SettingsStore.remove(.tavily)==errSecSuccess && SettingsStore.status(.tavily)==errSecItemNotFound
        // The answers to the unsaved-key question, without showing it.
        prefsWindow?.close();openSettings()
        guard let pasted=prefsKeys[.groq],let reopenButton=prefsReopen,let open=prefsWindow else{return false}
        let nothingToAsk=unsavedKeys().isEmpty && windowShouldClose(open)
        pasted.stringValue="test-only-pasted"
        let kept=unsavedKeys()==[.groq] && !settle([.groq],.alertThirdButtonReturn) && pasted.stringValue=="test-only-pasted" && saved(.groq)==nil
        let discarded=settle([.groq],.alertSecondButtonReturn) && pasted.stringValue=="" && saved(.groq)==nil
        pasted.stringValue="bad value"
        let refused = !settle([.groq],.alertFirstButtonReturn) && saved(.groq)==nil
        pasted.stringValue="test-only-pasted"
        let stored=settle([.groq],.alertFirstButtonReturn) && saved(.groq)=="test-only-pasted" && !reopenButton.isHidden
            && prefsKeyStatus[.groq]?.stringValue=="Key saved. Reopen DeepDive to use it"
        let asked=nothingToAsk && kept && discarded && refused && stored && SettingsStore.remove(.groq)==errSecSuccess
        prefsWindow?.close()
        return openClean && savedOne && rejectedOne && rejectedBoth && savedBoth && cleanReopen && blankPreserved && removedOne && removedBoth && asked
    }
    func fixtureClick(_ id:String, attempts:Int=2,_ completion:@escaping ()->Void) {
        let count=smokeEvents.count
        window.makeKeyAndOrderFront(nil);window.makeFirstResponder(web)
        web.evaluateJavaScript("(() => {const b=document.getElementById('" + id + "').getBoundingClientRect();return [b.x+b.width/2,b.y+b.height/2]})()"){ [weak self] value,_ in
            guard let self,let coords=value as? [Double],coords.count==2 else { completion();return }
            let screenY=self.web.isFlipped ? coords[1] : self.web.bounds.height-coords[1]
            let point=self.web.convert(NSPoint(x:coords[0],y:screenY),to:nil)
            let t=ProcessInfo.processInfo.systemUptime
            for (offset,eventType) in [NSEvent.EventType.mouseMoved,.leftMouseDown,.leftMouseUp].enumerated() {
                if let event=NSEvent.mouseEvent(with:eventType,location:point,modifierFlags:[],timestamp:t + Double(offset)*0.005,windowNumber:self.window.windowNumber,context:nil,eventNumber:Int(t*10)+offset,clickCount:1,pressure:1) { NSApp.postEvent(event,atStart:false) }
            }
            DispatchQueue.main.asyncAfter(deadline:.now()+0.75) {
                if attempts>1 && self.smokeEvents.count==count {self.fixtureClick(id,attempts:attempts-1,completion)}
                else {completion()}
            }
        }
    }
    #endif
    func webView(_ webView:WKWebView, didFinish nav:WKNavigation!) {
        guard policy.local(webView.url) else{return}; status.isHidden=true; web.isHidden=false
        #if FIELDWORK_SMOKE
        webView.evaluateJavaScript("document.getElementById('fixture')?.textContent") { [weak self] value, error in
            guard let self, error==nil,value as? String=="DeepDive native fixture",let dir=ProcessInfo.processInfo.environment["FIELDWORK_SMOKE_DIR"] else{return}
            let u=URL(string:"http://127.0.0.1:\(self.port)/api/runs/0123456789abcdef0123456789abcdef/dossier.md")!
            let weekly=URL(string:"http://127.0.0.1:\(self.port)/api/change-reports/presentation.pptx")!
            let deck=URL(string:"http://127.0.0.1:\(self.port)/api/runs/0123456789abcdef0123456789abcdef/presentation.pptx")!
            let tests=[self.policy.exportName(weekly)?.hasSuffix(".pptx")==true,self.policy.exportName(deck)?.hasSuffix(".pptx")==true,self.policy.exportName(u) != nil,self.policy.local(webView.url),!self.policy.local(URL(string:"http://127.0.0.1:\(self.port+1)/")),!self.policy.local(URL(string:"https://example.org/")),!self.policy.external(URL(string:"file:///tmp/x")!),self.policy.external(URL(string:"https://example.org/")!),self.policy.exportName(URL(string:"http://127.0.0.1:\(self.port)/api/config")!) == nil]
            let folder=URL(fileURLWithPath:dir)
            self.web.evaluateJavaScript("document.querySelector('#source').click();document.querySelector('#export').click();void 0") { _,_ in
                DispatchQueue.main.asyncAfter(deadline:.now()+0.4) {
                    let blocked=self.smokeEvents.isEmpty
                    self.fixtureClick("source") {
                        self.fixtureClick("export") {
                            let settingsOK=self.smokeSettings()
                            let ok=tests.allSatisfy({$0}) && blocked && self.smokeEvents == ["source","export"] && settingsOK
                            try? Data((ok ? "ok" : "scriptBlocked=" + String(blocked) + " native events=" + self.smokeEvents.joined(separator:",")+" settings="+String(settingsOK)).utf8)
                                .write(to:folder.appendingPathComponent(ok ? "web-ok":"reason"))
                            NSApp.terminate(nil)
                        }
                    }
                }
            }
        }
        #endif
    }
    func webView(_ webView:WKWebView,didFailProvisionalNavigation nav:WKNavigation!,withError error:Error) {
        if (error as NSError).code != NSURLErrorCancelled && (error as NSError).domain != WKError.errorDomain {
            show("DeepDive could not connect to its local engine. Quit and reopen the app.")
        }
    }
    func webView(_ webView:WKWebView,decidePolicyFor a:WKNavigationAction,decisionHandler:@escaping(WKNavigationActionPolicy)->Void) {
        guard let u=a.request.url else { decisionHandler(.cancel); return }
        if u.path != "/settings" && policy.exportName(u) == nil && policy.local(u) && a.targetFrame?.isMainFrame == true { decisionHandler(.allow); return }
        decisionHandler(.cancel)
    }
    func webView(_ webView:WKWebView,createWebViewWith configuration:WKWebViewConfiguration,for a:WKNavigationAction,windowFeatures:WKWindowFeatures)->WKWebView? {
        // Isolated trusted-click handling routes new tabs. Scripted windows never get a browser.
        nil
    }
    func userContentController(_ userContentController:WKUserContentController,didReceive m:WKScriptMessage) {
        guard m.frameInfo.isMainFrame, policy.local(m.frameInfo.request.url), policy.local(web.url), let body=m.body as? [String:String] else { return }
        if m.name=="fieldworkLink",body["action"]=="savePDF" {saveReportPDF();return}
        if m.name=="native" && body["action"]=="print" { printPage(); return }
        guard m.name=="fieldworkLink", let text=body["url"], let u=URL(string:text) else {return}
        if policy.local(u) && u.path=="/settings" && u.fragment==nil && u.query==nil {openSettings(); return}
        #if FIELDWORK_SMOKE
        if policy.exportName(u) != nil { smokeEvents.append("export") }
        else if policy.external(u) { smokeEvents.append("source") }
        #else
        if let name=policy.exportName(u) {save(u,name)}
        else if policy.external(u) {NSWorkspace.shared.open(u)}
        #endif
    }
    @objc func printPage() {
        guard policy.local(web.url) else { return }
        let op=web.printOperation(with:boundedPrintInfo(defaultPaper:false)); op.showsPrintPanel=true
        op.runModal(for:window,delegate:nil,didRun:nil,contextInfo:nil)
    }
    @objc func saveReportPDF(){
        guard policy.local(web.url) else{return}
        pdfSaver.offer(web:web,window:window){[weak self] ok,message in if !ok && !message.isEmpty{self?.alert(message)}}
    }
    func save(_ source:URL,_ name:String) {
        let panel=NSSavePanel(); panel.nameFieldStringValue=name; panel.canCreateDirectories=true
        let ext=name.hasSuffix(".zip") ? "zip" : (source.pathExtension=="pptx" ? "pptx" : (name.hasSuffix(".json") ? "json":"md"))
        panel.allowedContentTypes=[UTType(filenameExtension:ext) ?? (ext=="md" ? .plainText:.data)]
        panel.beginSheetModal(for:window){[weak self] choice in
            guard choice == .OK,let self,let destination=panel.url, self.policy.exportName(source)==name else{return}
            self.session.dataTask(with:source) { data,response,error in
                let expected=ext=="zip" ? "application/zip" : (ext=="pptx" ? "application/vnd.openxmlformats-officedocument.presentationml.presentation" : (ext=="json" ? "application/json" : "text/markdown"))
                guard error==nil,let response=response as? HTTPURLResponse,response.statusCode==200,response.url==source,response.mimeType==expected,let data else {DispatchQueue.main.async{ self.alert("Could not export this report. No file was saved.") };return}
                do {try data.write(to:destination,options:.atomic)} catch {DispatchQueue.main.async{ self.alert("The file could not be saved to that location.") }}
            }.resume()
        }
    }
    func alert(_ message:String) { let alert=NSAlert(); alert.messageText="DeepDive"; alert.informativeText=message; alert.beginSheetModal(for:window) }
}

let app=NSApplication.shared
if CommandLine.arguments==[CommandLine.arguments[0],"--deepdive-pdf-worker"] {
    app.setActivationPolicy(.accessory);let worker=PDFWorker();DispatchQueue.main.async{worker.start()};withExtendedLifetime(worker){app.run()}
} else {
    let shell=Shell();app.delegate=shell;withExtendedLifetime(shell){app.run()}
}
