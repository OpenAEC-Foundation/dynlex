#include "dapServer.h"
#include "../compiler/bodyCheckMode.h"
#include "../lsp/stdioTransport.h"
#include "llvm/ADT/SmallString.h"
#include "llvm/ADT/StringRef.h"
#include "llvm/Support/FileSystem.h"
#include "llvm/Support/FileUtilities.h"
#include "llvm/Support/Program.h"
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>
#include <optional>
#include <vector>

namespace dap {

namespace {

std::string miError(const MiRecord &result, std::string fallback) { return result.values.value("msg", std::move(fallback)); }

class DebugCompilation {
  public:
	DebugCompilation(
		const std::string &compiler, const std::string &source, const std::string &output, std::string_view checkMode
	) {
		if (compiler.empty()) {
			error = "Failed to find the DynLex compiler executable";
			return;
		}
		if (auto ec = llvm::sys::fs::createTemporaryFile("dynlex_dap_stdout", "log", stdoutPath)) {
			error = "Failed to create compiler stdout log: " + ec.message();
			return;
		}
		stdoutCleanup.setFile(stdoutPath);
		if (auto ec = llvm::sys::fs::createTemporaryFile("dynlex_dap_stderr", "log", stderrPath)) {
			error = "Failed to create compiler stderr log: " + ec.message();
			return;
		}
		stderrCleanup.setFile(stderrPath);

		const std::string checkArg = "--check=" + std::string(checkMode);
		std::vector<llvm::StringRef> arguments = {compiler, source, "-g", "-O0", checkArg, "-o", output};
		std::vector<std::optional<llvm::StringRef>> redirects = {
			std::nullopt,
			llvm::StringRef(stdoutPath),
			llvm::StringRef(stderrPath),
		};
		bool executionFailed = false;
		process = llvm::sys::ExecuteNoWait(compiler, arguments, std::nullopt, redirects, 0, &error, &executionFailed);
		if (executionFailed && error.empty())
			error = "Failed to start the DynLex compiler";
	}

	std::string wait() {
		if (!error.empty())
			return error;
		auto result = llvm::sys::Wait(process, std::nullopt, &error);
		if (!error.empty())
			return error;
		if (result.ReturnCode == 0)
			return {};

		auto readLog = [](llvm::StringRef path) {
			std::ifstream file(path.str(), std::ios::binary);
			return std::string(std::istreambuf_iterator<char>(file), std::istreambuf_iterator<char>());
		};
		std::string diagnostics = readLog(stdoutPath) + readLog(stderrPath);
		return diagnostics.empty() ? "Compiler exited with status " + std::to_string(result.ReturnCode) : diagnostics;
	}

  private:
	llvm::SmallString<128> stdoutPath;
	llvm::SmallString<128> stderrPath;
	llvm::FileRemover stdoutCleanup;
	llvm::FileRemover stderrCleanup;
	llvm::sys::ProcessInfo process;
	std::string error;
};

} // namespace

DapServer::DapServer(std::unique_ptr<lsp::Transport> transport, std::string executablePath)
	: transport(std::move(transport)), debugger(createDebuggerAdapter()), executablePath(std::move(executablePath)) {}

DapServer::~DapServer() { closeSession(); }

void DapServer::run() {
	running = true;
	log("DAP server started");

	while (running && transport && transport->isConnected()) {
		std::string message = readMessage();
		if (message.empty())
			break;

		try {
			Json j = Json::parse(message);
			handleMessage(j);
		} catch (const Json::parse_error &e) {
			log("JSON parse error: " + std::string(e.what()));
		}
	}

	closeSession();
}

// --- Message I/O (Content-Length framing, same as LSP) ---

std::string DapServer::readMessage() {
	if (!transport || !transport->isConnected())
		return "";

	std::string headers;
	char c;
	int consecutiveNewlines = 0;

	while (running && transport->isConnected()) {
		lsp::TransferSize n = transport->read(&c, 1);
		if (n <= 0)
			return "";
		headers += c;
		if (c == '\n') {
			consecutiveNewlines++;
			if (consecutiveNewlines >= 2 || (headers.size() >= 4 && headers.substr(headers.size() - 4) == "\r\n\r\n")) {
				break;
			}
		} else if (c != '\r') {
			consecutiveNewlines = 0;
		}
	}

	size_t contentLength = 0;
	std::string key = "Content-Length:";
	size_t pos = headers.find(key);
	if (pos != std::string::npos) {
		pos += key.length();
		while (pos < headers.size() && headers[pos] == ' ')
			pos++;
		size_t endPos = headers.find_first_of("\r\n", pos);
		contentLength = std::stoull(headers.substr(pos, endPos - pos));
	}

	if (contentLength == 0)
		return "";

	std::string body(contentLength, '\0');
	size_t totalRead = 0;
	while (totalRead < contentLength && running && transport->isConnected()) {
		lsp::TransferSize n = transport->read(&body[totalRead], contentLength - totalRead);
		if (n <= 0)
			return "";
		totalRead += n;
	}

	return body;
}

void DapServer::sendJson(Json msg) {
	std::lock_guard<std::mutex> lock(writeMutex);
	if (!transport || !transport->isConnected())
		return;

	msg["seq"] = seq++;
	std::string body = msg.dump();
	std::string header = "Content-Length: " + std::to_string(body.length()) + "\r\n\r\n";
	std::string full = header + body;

	size_t totalSent = 0;
	while (totalSent < full.size() && transport->isConnected()) {
		lsp::TransferSize n = transport->write(full.c_str() + totalSent, full.size() - totalSent);
		if (n <= 0)
			break;
		totalSent += n;
	}
}

void DapServer::sendResponse(int requestSeq, const std::string &command, const Json &body) {
	Json response = {
		{"type", "response"}, {"request_seq", requestSeq}, {"success", true}, {"command", command}, {"body", body},
	};
	sendJson(std::move(response));
}

void DapServer::sendErrorResponse(int requestSeq, const std::string &command, const std::string &message) {
	Json response = {
		{"type", "response"}, {"request_seq", requestSeq}, {"success", false}, {"command", command}, {"message", message},
	};
	sendJson(std::move(response));
}

void DapServer::sendEvent(const std::string &event, const Json &body) {
	Json ev = {
		{"type", "event"},
		{"event", event},
		{"body", body},
	};
	sendJson(std::move(ev));
}

// --- Message dispatch ---

void DapServer::handleMessage(const Json &msg) {
	std::string type = msg.value("type", "");
	if (type != "request")
		return;

	std::string command = msg.value("command", "");
	int reqSeq = msg.value("seq", 0);
	Json args = msg.value("arguments", Json::object());

	log("Request: " + command);

	if (command == "initialize")
		handleInitialize(reqSeq, args);
	else if (command == "launch")
		handleLaunch(reqSeq, args);
	else if (command == "restart")
		handleRestart(reqSeq, args);
	else if (command == "setBreakpoints")
		handleSetBreakpoints(reqSeq, args);
	else if (command == "setExceptionBreakpoints")
		handleSetExceptionBreakpoints(reqSeq, args);
	else if (command == "configurationDone")
		handleConfigurationDone(reqSeq, args);
	else if (command == "threads")
		handleThreads(reqSeq, args);
	else if (command == "stackTrace")
		handleStackTrace(reqSeq, args);
	else if (command == "scopes")
		handleScopes(reqSeq, args);
	else if (command == "variables")
		handleVariables(reqSeq, args);
	else if (command == "continue")
		handleContinue(reqSeq, args);
	else if (command == "next")
		handleNext(reqSeq, args);
	else if (command == "stepIn")
		handleStepIn(reqSeq, args);
	else if (command == "stepOut")
		handleStepOut(reqSeq, args);
	else if (command == "pause")
		handlePause(reqSeq, args);
	else if (command == "disconnect")
		handleDisconnect(reqSeq, args);
	else {
		sendErrorResponse(reqSeq, command, "Unsupported command: " + command);
	}
}

// --- DAP request handlers ---

void DapServer::handleInitialize(int reqSeq, const Json & /*args*/) {
	Capabilities caps;
	sendResponse(reqSeq, "initialize", caps);
	sendEvent("initialized");
}

void DapServer::handleLaunch(int reqSeq, const Json &args) {
	if (gdbReaderThread.joinable()) {
		sendErrorResponse(reqSeq, "launch", "This debug session has already been launched");
		return;
	}
	if (std::string error = prepareProgram(args, false); !error.empty()) {
		sendErrorResponse(reqSeq, "launch", error);
		return;
	}
	sendResponse(reqSeq, "launch", Json::object());
}

void DapServer::handleRestart(int reqSeq, const Json &args) {
	if (launchArguments.is_null() || !gdbReaderThread.joinable()) {
		sendErrorResponse(reqSeq, "restart", "There is no launched program to restart");
		return;
	}
	const Json requested = args.value("arguments", launchArguments);
	std::string error = prepareProgram(requested, true);
	if (error.empty())
		error = startProgram();
	if (!error.empty()) {
		sendErrorResponse(reqSeq, "restart", error);
		return;
	}
	sendResponse(reqSeq, "restart", Json::object());
}

std::string DapServer::prepareProgram(const Json &args, bool restart) {
	std::string program = args.value("program", "");
	if (program.empty())
		return "No 'program' specified in launch configuration";

	std::string_view checkMode = bodyCheckModeName(BodyCheckMode::Needed);
	if (auto option = args.find("check"); option != args.end()) {
		const auto *value = option->get_ptr<const std::string *>();
		if (!value || !parseBodyCheckMode(*value))
			return "Invalid 'check' setting. Expected needed, project, or all.";
		checkMode = *value;
	}

	if (!debugger->isSupported())
		return debugger->unsupportedReason();

	program = std::filesystem::absolute(program).string();
	std::string cwd = args.value("cwd", "");
	if (cwd.empty())
		cwd = std::filesystem::current_path().string();

	std::string output = buildOutput;
	llvm::FileRemover unusedOutput;
	if (output.empty() || std::filesystem::path(output).parent_path() != std::filesystem::path(program).parent_path()) {
		llvm::SmallString<256> unique;
		if (auto ec = llvm::sys::fs::createUniqueFile(program + ".%%%%%%.debug_bin", unique))
			return "Failed to create a debug build output: " + ec.message();
		output = unique.str().str();
		unusedOutput.setFile(output);
	}

	// Start the compiler before waiting for the old program to exit. The compiler
	// never writes the image GDB still has open.
	stoppingInferior = restart;
	imageReady = false;
	DebugCompilation compilation(findSelfPath(), program, output, checkMode);
	std::string stopError = restart ? stopProgram() : std::string();
	std::string compileError = compilation.wait();
	if (!stopError.empty())
		return stopError;
	if (!compileError.empty())
		return "Compilation failed\n" + compileError;

	if (!restart) {
		std::string error;
		if (!debugger->launch("gdb", error))
			return error.empty() ? "Failed to launch GDB" : error;
		// The reader delivers MI replies while the request thread waits for them.
		gdbReaderThread = std::thread(&DapServer::gdbReaderLoop, this);
		for (const char *setting : {"gdb-set mi-async on", "gdb-set confirm off"}) {
			MiRecord reply = debugger->sendAndWait(setting);
			if (reply.recordClass != "done")
				return miError(reply, "Failed to configure GDB");
		}
	}

	if (output != buildOutput) {
		removeBuildFiles();
		unusedOutput.releaseFile();
		buildOutput = output;
		debugImage = output + ".run.debug_bin";
	}

	// Recreate the image with a new inode so GDB can finish reading the old
	// symbols through its existing handle while loading the replacement.
	std::error_code fileError;
	std::filesystem::remove(debugImage, fileError);
	if (fileError)
		return "Failed to remove the previous debug image: " + fileError.message();
	std::filesystem::copy_file(buildOutput, debugImage, fileError);
	if (fileError)
		return "Failed to publish the debug image: " + fileError.message();

	MiRecord directory = debugger->sendAndWait("environment-cd " + Json(cwd).dump());
	if (directory.recordClass != "done")
		return miError(directory, "Failed to set the program working directory");
	MiRecord symbols = debugger->sendAndWait("file-exec-and-symbols " + Json(debugImage).dump());
	if (symbols.recordClass != "done")
		return miError(symbols, "Failed to load the debug image");

	launchArguments = args;
	stopOnEntry = args.value("stopOnEntry", false);
	imageReady = true;
	return {};
}

std::string DapServer::startProgram() {
	if (!imageReady)
		return "There is no debug image ready to run";
	imageReady = false;
	stoppingInferior = false;
	MiRecord reply = debugger->sendAndWait(stopOnEntry ? "exec-run --start" : "exec-run");
	return reply.recordClass == "running" ? std::string() : miError(reply, "Failed to run the debug image");
}

std::string DapServer::stopProgram() {
	if (!inferiorAlive)
		return {};
	MiRecord reply = debugger->sendAndWait("interpreter-exec console \"kill\"");
	// GDB reports thread-group-exited before acknowledging kill. The process
	// may also have exited naturally just before GDB received the command.
	return inferiorAlive ? miError(reply, "The old debugged process did not exit") : std::string();
}

void DapServer::handleSetBreakpoints(int reqSeq, const Json &args) {
	std::string sourcePath;
	if (args.contains("source") && args["source"].contains("path")) {
		sourcePath = args["source"]["path"].get<std::string>();
	}

	// Delete existing breakpoints for this file
	if (breakpointsByFile.count(sourcePath)) {
		for (int bpNum : breakpointsByFile[sourcePath]) {
			debugger->sendAndWait("break-delete " + std::to_string(bpNum));
		}
		breakpointsByFile.erase(sourcePath);
	}

	// Insert new breakpoints
	std::vector<Breakpoint> breakpoints;
	std::vector<int> gdbBpNums;

	if (args.contains("breakpoints")) {
		for (const auto &bp : args["breakpoints"]) {
			int line = bp.value("line", 0);
			std::string loc = sourcePath + ":" + std::to_string(line);

			MiRecord result = debugger->sendAndWait("break-insert " + Json(loc).dump());

			Breakpoint dapBp;
			dapBp.id = static_cast<int>(breakpoints.size() + 1);
			dapBp.source = {std::filesystem::path(sourcePath).filename().string(), sourcePath};

			if (result.recordClass == "done" && result.values.contains("bkpt")) {
				auto &bkpt = result.values["bkpt"];
				dapBp.verified = true;
				dapBp.line = std::stoi(bkpt.value("line", std::to_string(line)));
				int gdbNum = std::stoi(bkpt.value("number", "0"));
				gdbBpNums.push_back(gdbNum);
			} else {
				dapBp.verified = false;
				dapBp.line = line;
			}
			breakpoints.push_back(dapBp);
		}
	}

	breakpointsByFile[sourcePath] = gdbBpNums;
	sendResponse(reqSeq, "setBreakpoints", {{"breakpoints", breakpoints}});
}

void DapServer::handleSetExceptionBreakpoints(int reqSeq, const Json & /*args*/) {
	sendResponse(reqSeq, "setExceptionBreakpoints", {{"breakpoints", Json::array()}});
}

void DapServer::handleConfigurationDone(int reqSeq, const Json & /*args*/) {
	if (std::string error = startProgram(); !error.empty()) {
		sendErrorResponse(reqSeq, "configurationDone", error);
		return;
	}
	sendResponse(reqSeq, "configurationDone", Json::object());
}

void DapServer::handleThreads(int reqSeq, const Json & /*args*/) {
	MiRecord result = debugger->sendAndWait("thread-info");

	std::vector<Thread> threads;
	if (result.values.contains("threads")) {
		for (const auto &t : result.values["threads"]) {
			Thread thread;
			thread.id = std::stoi(t.value("id", "1"));
			thread.name = t.value("name", t.value("target-id", "Thread " + t.value("id", "1")));
			threads.push_back(thread);
		}
	}

	if (threads.empty()) {
		threads.push_back({1, "Main Thread"});
	}

	sendResponse(reqSeq, "threads", {{"threads", threads}});
}

void DapServer::handleStackTrace(int reqSeq, const Json & /*args*/) {
	MiRecord result = debugger->sendAndWait("stack-list-frames");

	std::vector<StackFrame> frames;
	if (result.values.contains("stack")) {
		for (const auto &f : result.values["stack"]) {
			// GDB MI wraps each frame in a "frame" key
			const auto &frame = f.contains("frame") ? f["frame"] : f;
			StackFrame sf;
			sf.id = std::stoi(frame.value("level", "0"));
			sf.name = demangleFunctionName(frame.value("func", "??"));
			sf.line = std::stoi(frame.value("line", "0"));
			sf.column = 0;

			if (frame.contains("fullname")) {
				std::string fullname = frame["fullname"].get<std::string>();
				sf.source = {std::filesystem::path(fullname).filename().string(), fullname};
			} else if (frame.contains("file")) {
				std::string file = frame["file"].get<std::string>();
				sf.source = {std::filesystem::path(file).filename().string(), file};
			}

			frames.push_back(sf);
		}
	}

	sendResponse(reqSeq, "stackTrace", {{"stackFrames", frames}, {"totalFrames", frames.size()}});
}

void DapServer::handleScopes(int reqSeq, const Json & /*args*/) {
	std::vector<Scope> scopes = {
		{"Locals", localsRef, false},
		{"Arguments", argsRef, false},
	};
	sendResponse(reqSeq, "scopes", {{"scopes", scopes}});
}

void DapServer::handleVariables(int reqSeq, const Json &args) {
	int ref = args.value("variablesReference", 0);

	MiRecord result = debugger->sendAndWait("stack-list-variables --all-values");

	std::vector<Variable> vars;
	if (result.values.contains("variables")) {
		for (const auto &v : result.values["variables"]) {
			std::string name = v.value("name", "");
			std::string value = v.value("value", "");
			std::string arg = v.value("arg", "0");

			// Filter by scope: ref=1 for locals (arg=0), ref=2 for arguments (arg=1)
			bool isArg = (arg == "1");
			if ((ref == localsRef && isArg) || (ref == argsRef && !isArg)) {
				continue;
			}

			Variable var;
			var.name = name;
			var.value = value;
			vars.push_back(var);
		}
	}

	sendResponse(reqSeq, "variables", {{"variables", vars}});
}

void DapServer::handleContinue(int reqSeq, const Json & /*args*/) {
	debugger->send("exec-continue");
	sendResponse(reqSeq, "continue", {{"allThreadsContinued", true}});
}

void DapServer::handleNext(int reqSeq, const Json & /*args*/) {
	debugger->send("exec-next");
	sendResponse(reqSeq, "next", Json::object());
}

void DapServer::handleStepIn(int reqSeq, const Json & /*args*/) {
	debugger->send("exec-step");
	sendResponse(reqSeq, "stepIn", Json::object());
}

void DapServer::handleStepOut(int reqSeq, const Json & /*args*/) {
	debugger->send("exec-finish");
	sendResponse(reqSeq, "stepOut", Json::object());
}

void DapServer::handlePause(int reqSeq, const Json & /*args*/) {
	debugger->send("exec-interrupt");
	sendResponse(reqSeq, "pause", Json::object());
}

void DapServer::handleDisconnect(int reqSeq, const Json & /*args*/) {
	if (closeSession())
		sendResponse(reqSeq, "disconnect", Json::object());
	else
		sendErrorResponse(reqSeq, "disconnect", "GDB did not shut down cleanly");
}

bool DapServer::closeSession() {
	stoppingInferior = true;
	running = false;
	bool exited = debugger->terminate();
	if (gdbReaderThread.joinable())
		gdbReaderThread.join();
	removeBuildFiles();
	return exited;
}

void DapServer::removeBuildFiles() {
	if (buildOutput.empty())
		return;
	for (const std::string &path : {debugImage, buildOutput, buildOutput + ".o"}) {
		if (auto error = llvm::sys::fs::remove(path))
			log("Failed to remove " + path + ": " + error.message());
	}
	debugImage.clear();
	buildOutput.clear();
}

// --- GDB reader thread ---

void DapServer::gdbReaderLoop() {
	MiRecord record;
	while (debugger->readRecord(record)) {
		if (record.type == MiRecord::Prompt)
			continue;
		if (record.type == MiRecord::Result) {
			debugger->deliverResult(record);
		} else {
			handleGdbRecord(record);
		}
	}
}

void DapServer::handleGdbRecord(const MiRecord &record) {
	if (record.type == MiRecord::NotifyAsync) {
		if (record.recordClass == "thread-group-started")
			inferiorAlive = true;
		else if (record.recordClass == "thread-group-exited")
			inferiorAlive = false;
		else if (running && (record.recordClass == "thread-created" || record.recordClass == "thread-exited")) {
			int id = std::stoi(record.values.at("id").get<std::string>());
			sendEvent("thread", {{"reason", record.recordClass == "thread-created" ? "started" : "exited"}, {"threadId", id}});
		}
		return;
	}
	if (!running)
		return;
	if (record.type == MiRecord::ExecAsync && !stoppingInferior) {
		if (record.recordClass == "stopped") {
			std::string reason = record.values.value("reason", "");

			if (reason == "exited-normally" || reason == "exited" || reason == "exited-signalled") {
				sendEvent("terminated");
			} else {
				// breakpoint-hit, end-stepping-range, signal-received, etc.
				std::string dapReason = "pause";
				if (reason == "breakpoint-hit")
					dapReason = "breakpoint";
				else if (reason == "end-stepping-range")
					dapReason = "step";
				else if (reason == "function-finished")
					dapReason = "step";
				else if (reason == "signal-received")
					dapReason = "exception";

				int threadId = 1;
				if (record.values.contains("thread-id")) {
					threadId = std::stoi(record.values["thread-id"].get<std::string>());
				}

				sendEvent(
					"stopped", {
								   {"reason", dapReason},
								   {"threadId", threadId},
								   {"allThreadsStopped", true},
							   }
				);
			}
		} else if (record.recordClass == "running") {
			sendEvent("continued", {{"threadId", 1}, {"allThreadsContinued", true}});
		}
	} else if (record.type == MiRecord::TargetStream) {
		sendEvent("output", {{"category", "stdout"}, {"output", record.streamText}});
	} else if (record.type == MiRecord::ConsoleStream) {
		sendEvent("output", {{"category", "console"}, {"output", record.streamText}});
	}
}

// --- Helpers ---

std::string DapServer::findSelfPath() const {
	if (!executablePath.empty()) {
		if (std::filesystem::path(executablePath).is_absolute())
			return executablePath;
		return std::filesystem::absolute(executablePath).string();
	}
	return "";
}

std::string DapServer::demangleFunctionName(const std::string &mangled) {
	if (mangled == "main" || mangled == "??" || mangled.empty()) {
		return mangled;
	}

	// Reverse getPatternFunctionName: strip type suffix (_i32_i32), replace _ with space
	std::string name = mangled;

	// Strip type suffixes: find last segment of _typeN patterns
	// Type suffixes look like _i8, _i16, _i32, _i64, _f32, _f64, _bool, _string, _void, _ptr
	while (true) {
		size_t lastUnderscore = name.rfind('_');
		if (lastUnderscore == std::string::npos || lastUnderscore == 0)
			break;

		std::string suffix = name.substr(lastUnderscore + 1);
		if (suffix == "i8" || suffix == "i16" || suffix == "i32" || suffix == "i64" || suffix == "f32" || suffix == "f64" ||
			suffix == "bool" || suffix == "string" || suffix == "void" || suffix == "ptr") {
			name = name.substr(0, lastUnderscore);
		} else {
			break;
		}
	}

	// Replace remaining underscores with spaces
	for (char &c : name) {
		if (c == '_')
			c = ' ';
	}

	return name;
}

void DapServer::log(const std::string &msg) { std::cerr << "[DAP] " << msg << std::endl; }

} // namespace dap
