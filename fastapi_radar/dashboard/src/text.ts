import { createContext, useContext } from "react";
import { readPreference } from "./settings";

export const LANGUAGES = { en: "English", zh: "中文" } as const;
export type Language = keyof typeof LANGUAGES;

const plural = (count: number, one: string, many: string) =>
  `${count.toLocaleString("en")} ${count === 1 ? one : many}`;

const en = {
  pages: {
    requests: "Requests",
    issues: "Issues",
    endpoints: "Endpoints",
    calls: "Calls",
    logs: "Logs",
    tasks: "Tasks",
  },
  live: "Live",
  paused: "Paused",
  liveHint: "New requests appear as they happen",
  pausedHint: "New requests wait until you go live again",
  settings: "Settings",
  theme: "Theme",
  themes: { auto: "System", light: "Light", dark: "Dark" },
  language: "Language",
  shortcutMove: "Next and previous",
  shortcutFilter: "Filter",
  shortcutCopy: "Copy for agent",
  clear: "Delete recorded data",
  clearConfirm: "Delete everything?",
  clearFailed: "Could not delete the data.",
  version: (version: string) => `FastAPI Radar ${version}`,

  offline: "Radar does not answer. Trying again.",
  loadFailed: "Could not load this.",
  tryAgain: "Try again",
  loading: "Loading",
  loadOlder: "Load older",
  close: "Close",
  back: "Back to the list",

  kinds: { sql: "SQL", http: "HTTP", llm: "Model", app: "Your code" },
  filterLabel: "Filter requests",
  filterPlaceholder: "Filter: status:500  /orders  slower:200ms",
  clearFilter: "Clear the filter",
  filterHelp: "Filter help",
  filterExamples: [
    ["/orders", "path contains /orders"],
    ["status:5xx", "server errors, or an exact code such as status:404"],
    ["method:POST", "one method"],
    ["slower:200ms", "took longer than 200 ms"],
    ["has:error", "raised an exception or answered 5xx"],
    ["has:repeat", "ran the same query again and again"],
    ["has:llm", "asked a model. Also has:sql and has:http"],
    ["-/health", "a minus sign leaves out"],
  ],
  noRequests: "No requests yet",
  noRequestsHint: "Open a page of your app or call its API. The request will show up here.",
  noMatch: "No request matches this filter",
  selectRequest: "Select a request to see what happened in it.",
  wrongFilter: (reason: string) => reason,
  gone: "This has been deleted. Radar keeps only the newest requests.",
  noAnswer: "no answer",
  took: (duration: string) => `in ${duration}`,

  copyForAgent: "Copy for agent",
  copied: "Copied",
  copyFailed: "Copying failed",
  copyCurl: "Copy as cURL",
  copy: "Copy",
  replay: "Replay",
  replayConfirm: (method: string) => `Send ${method} again?`,
  replayWithoutLogin: (method: string) => `Send ${method} without its login?`,
  replaying: "Sending",
  notReplayable:
    "This request was too long to store or contained secrets, so it cannot be sent again.",
  replayTimeout: "The app did not answer the replay in time.",
  replayFailed: "The replay failed.",

  raisedIn: (source: string, name: string) => `${source} in ${name}`,
  traceback: "Traceback",
  timeSpent: "Where the time went",
  calls: (count: number) => plural(count, "call", "calls"),
  callsCut: (count: number) => `Only the first ${count.toLocaleString("en")} calls are stored.`,
  showAll: (count: number) => `Show all ${count.toLocaleString("en")}`,
  noCalls: "This request ran no queries and called no other service.",
  times: (count: number) => `${count} ×`,
  repeatedSql: (count: number) => `The same query ran ${count} times.`,
  repeatedSqlHint: "Load the rows together, for example with selectinload() or one IN query.",
  repeatedHttp: (count: number) => `The same address was called ${count} times.`,
  repeatedHttpHint: "Ask for everything in one call, or keep the answer.",
  afterResponse: (duration: string) =>
    `The answer was sent after ${duration}. The rest ran in the background.`,
  calledFrom: "Called from",
  parameters: "Parameters",
  parameterSets: (count: number) => `first of ${count} sets`,
  rows: (count: number) => plural(count, "row", "rows"),
  tokensIn: (count: number) => `${count.toLocaleString("en")} tokens in`,
  tokensOut: (count: number) => `${count.toLocaleString("en")} out`,
  tokensPerSecond: (count: number) => `${count.toLocaleString("en")} tokens per second`,
  failedWith: (error: string) => `Failed with ${error}`,
  backgroundTasks: "Background tasks",
  request: "Request",
  response: "Response",
  headers: (count: number) => plural(count, "header", "headers"),
  noBody: "No body",
  from: (address: string) => `from ${address}`,
  trace: "Trace",

  issueKinds: {
    exception: "Exception",
    repeated_call: "Repeated call",
    slow_query: "Slow query",
  },
  issueCount: {
    exception: (count: number) => plural(count, "time", "times"),
    repeated_call: (count: number) => plural(count, "request", "requests"),
    slow_query: (count: number) => plural(count, "time", "times"),
  },
  issueWorst: {
    repeated_call: (value: string) => `up to ${value} times in one request`,
    slow_query: (value: string) => `up to ${value}`,
  },
  lastSeen: "last seen",
  noIssues: "Nothing is wrong",
  noIssuesHint: "Exceptions, repeated queries and slow queries of your app are collected here.",
  selectIssue: "Select an issue to see an example.",
  examples: "Recent requests",

  columns: {
    method: "Method",
    route: "Route",
    count: "Count",
    requests: "Requests",
    errors: "Errors",
    p50: "Typical",
    p95: "Slowest 5%",
    max: "Slowest",
    avg: "Average",
    total: "Total time",
    spent: "Time spent in",
    query: "Query",
    address: "Address",
    model: "Model",
    perRequest: "Per request",
    tokensIn: "Tokens in",
    tokensOut: "Tokens out",
    task: "Task",
    status: "Status",
    duration: "Duration",
    time: "Time",
    message: "Message",
  },
  noRoute: "No route matched",
  noEndpoints: "No traffic yet",
  noEndpointsHint: "Every route your app serves is listed here with its response times.",
  noCallGroups: {
    sql: "No queries yet",
    http: "No outgoing calls yet",
    llm: "No model calls yet",
  },
  noCallGroupsHint: {
    sql: "Pass your SQLAlchemy engine to Radar with db_engine to see queries here.",
    http: "Calls made with httpx, requests or aiohttp while serving a request are listed here.",
    llm: "Calls to OpenAI, Anthropic, Gemini and compatible APIs are listed here.",
  },
  kindLabel: "Kind of call",
  selectCall: "Select a call to see where it comes from.",
  showRequests: "Show all requests",
  ranFrom: "Where it is called",
  ranElsewhere: "Where else it is called",

  logLevel: "Level",
  allLevels: "All levels",
  andAbove: (level: string) => `${level} and above`,
  searchLogs: "Search messages",
  noLogs: "No logs yet",
  noLogsHint: "Call radar.attach_logger() to record what your app logs.",
  noLogsMatch: "No log matches",
  openRequest: "Open the request",
  noTasks: "No background tasks yet",
  noTasksHint: "Decorate a task with track_background_task(radar.get_session) to follow it here.",
  taskStatus: { running: "Running", completed: "Completed", failed: "Failed" },

  connectAgent: "Connect agent",
  connectTitle: "Connect your coding agent",
  connectText:
    "Your agent can then look up issues, requests, queries and logs by itself. It can only read, not change or replay anything.",
  connectAuth:
    "This dashboard is protected, so send the header that your login expects. For a username and password that is Authorization: Basic, followed by user:password in Base64.",
  agent: "Agent",
  otherAgent: "Other",
  connectThen: "Then ask, for example:",
  connectPrompt: "Look at the latest issue in Radar and fix it.",
};

type Text = typeof en;

const zh: Text = {
  pages: {
    requests: "请求",
    issues: "问题",
    endpoints: "接口",
    calls: "调用",
    logs: "日志",
    tasks: "任务",
  },
  live: "实时",
  paused: "已暂停",
  liveHint: "新请求会即时出现",
  pausedHint: "恢复实时后才会显示新请求",
  settings: "设置",
  theme: "主题",
  themes: { auto: "跟随系统", light: "浅色", dark: "深色" },
  language: "语言",
  shortcutMove: "下一条 / 上一条",
  shortcutFilter: "筛选",
  shortcutCopy: "复制给智能体",
  clear: "删除已记录的数据",
  clearConfirm: "确定全部删除？",
  clearFailed: "无法删除数据。",
  version: (version) => `FastAPI Radar ${version}`,

  offline: "Radar 没有响应，正在重试。",
  loadFailed: "加载失败。",
  tryAgain: "重试",
  loading: "加载中",
  loadOlder: "加载更早的记录",
  close: "关闭",
  back: "返回列表",

  kinds: { sql: "SQL", http: "HTTP", llm: "模型", app: "你的代码" },
  filterLabel: "筛选请求",
  filterPlaceholder: "筛选：status:500  /orders  slower:200ms",
  clearFilter: "清除筛选",
  filterHelp: "筛选帮助",
  filterExamples: [
    ["/orders", "路径包含 /orders"],
    ["status:5xx", "服务器错误，也可以写具体状态码，如 status:404"],
    ["method:POST", "指定请求方法"],
    ["slower:200ms", "耗时超过 200 毫秒"],
    ["has:error", "抛出异常或返回 5xx"],
    ["has:repeat", "反复执行同一条查询"],
    ["has:llm", "调用了模型，还可以用 has:sql 和 has:http"],
    ["-/health", "前面加减号表示排除"],
  ],
  noRequests: "还没有请求",
  noRequestsHint: "打开你的应用页面或调用接口，请求就会出现在这里。",
  noMatch: "没有符合筛选条件的请求",
  selectRequest: "选择一个请求，查看其中发生了什么。",
  wrongFilter: () => "无法识别该筛选条件，点击 ? 查看可用的写法。",
  gone: "该内容已被删除。Radar 只保留最新的请求。",
  noAnswer: "无响应",
  took: (duration) => `耗时 ${duration}`,

  copyForAgent: "复制给智能体",
  copied: "已复制",
  copyFailed: "复制失败",
  copyCurl: "复制为 cURL",
  copy: "复制",
  replay: "重新发送",
  replayConfirm: (method) => `再次发送 ${method}？`,
  replayWithoutLogin: (method) => `不带登录信息发送 ${method}？`,
  replaying: "发送中",
  notReplayable: "该请求过长或包含敏感信息，未完整保存，因此无法重新发送。",
  replayTimeout: "应用未能及时响应重新发送的请求。",
  replayFailed: "重新发送失败。",

  raisedIn: (source, name) => `${source}，函数 ${name}`,
  traceback: "完整堆栈",
  timeSpent: "时间花在哪里",
  calls: (count) => `${count.toLocaleString("zh")} 次调用`,
  callsCut: (count) => `只保存前 ${count.toLocaleString("zh")} 次调用。`,
  showAll: (count) => `显示全部 ${count.toLocaleString("zh")} 项`,
  noCalls: "该请求没有执行查询，也没有调用其他服务。",
  times: (count) => `${count} ×`,
  repeatedSql: (count) => `同一条查询执行了 ${count} 次。`,
  repeatedSqlHint: "请一次性加载这些行，例如使用 selectinload() 或一条 IN 查询。",
  repeatedHttp: (count) => `同一个地址被调用了 ${count} 次。`,
  repeatedHttpHint: "请用一次调用取回全部数据，或缓存结果。",
  afterResponse: (duration) => `响应在 ${duration} 后已发送，其余部分在后台执行。`,
  calledFrom: "调用位置",
  parameters: "参数",
  parameterSets: (count) => `共 ${count} 组，显示第一组`,
  rows: (count) => `${count.toLocaleString("zh")} 行`,
  tokensIn: (count) => `输入 ${count.toLocaleString("zh")} 个 token`,
  tokensOut: (count) => `输出 ${count.toLocaleString("zh")} 个`,
  tokensPerSecond: (count) => `每秒 ${count.toLocaleString("zh")} 个 token`,
  failedWith: (error) => `失败：${error}`,
  backgroundTasks: "后台任务",
  request: "请求",
  response: "响应",
  headers: (count) => `${count} 个标头`,
  noBody: "没有正文",
  from: (address) => `来自 ${address}`,
  trace: "追踪",

  issueKinds: { exception: "异常", repeated_call: "重复调用", slow_query: "慢查询" },
  issueCount: {
    exception: (count) => `${count.toLocaleString("zh")} 次`,
    repeated_call: (count) => `${count.toLocaleString("zh")} 个请求`,
    slow_query: (count) => `${count.toLocaleString("zh")} 次`,
  },
  issueWorst: {
    repeated_call: (value) => `单个请求最多 ${value} 次`,
    slow_query: (value) => `最长 ${value}`,
  },
  lastSeen: "最近出现于",
  noIssues: "一切正常",
  noIssuesHint: "应用的异常、重复查询和慢查询会汇总在这里。",
  selectIssue: "选择一个问题，查看示例。",
  examples: "最近的请求",

  columns: {
    method: "方法",
    route: "路由",
    count: "次数",
    requests: "请求数",
    errors: "错误",
    p50: "中位数",
    p95: "最慢 5%",
    max: "最慢",
    avg: "平均",
    total: "总耗时",
    spent: "时间分布",
    query: "查询",
    address: "地址",
    model: "模型",
    perRequest: "单个请求",
    tokensIn: "输入 token",
    tokensOut: "输出 token",
    task: "任务",
    status: "状态",
    duration: "耗时",
    time: "时间",
    message: "消息",
  },
  noRoute: "没有匹配的路由",
  noEndpoints: "还没有流量",
  noEndpointsHint: "应用提供的每个路由及其响应时间都会列在这里。",
  noCallGroups: { sql: "还没有查询", http: "还没有对外调用", llm: "还没有模型调用" },
  noCallGroupsHint: {
    sql: "通过 db_engine 把 SQLAlchemy 引擎传给 Radar，即可在这里看到查询。",
    http: "处理请求时通过 httpx、requests 或 aiohttp 发出的调用会列在这里。",
    llm: "对 OpenAI、Anthropic、Gemini 及兼容接口的调用会列在这里。",
  },
  kindLabel: "调用类型",
  selectCall: "选择一个调用，查看它来自哪里。",
  showRequests: "查看全部请求",
  ranFrom: "调用位置",
  ranElsewhere: "其他调用位置",

  logLevel: "级别",
  allLevels: "所有级别",
  andAbove: (level) => `${level} 及以上`,
  searchLogs: "搜索消息",
  noLogs: "还没有日志",
  noLogsHint: "调用 radar.attach_logger() 即可记录应用的日志。",
  noLogsMatch: "没有匹配的日志",
  openRequest: "打开请求",
  noTasks: "还没有后台任务",
  noTasksHint: "用 track_background_task(radar.get_session) 装饰任务，即可在这里跟踪。",
  taskStatus: { running: "运行中", completed: "已完成", failed: "失败" },

  connectAgent: "连接智能体",
  connectTitle: "连接你的编程智能体",
  connectText: "连接后，智能体可以自行查看问题、请求、查询和日志。它只能读取，不能修改或重新发送。",
  connectAuth: "此面板受保护，请发送你的登录方式所需的标头。使用用户名和密码时为 Authorization: Basic，后接 Base64 编码的 user:password。",
  agent: "智能体",
  otherAgent: "其他",
  connectThen: "然后可以这样提问：",
  connectPrompt: "查看 Radar 中最新的问题并修复它。",
};

const TEXTS: Record<Language, Text> = { en, zh };

export const LANGUAGE_PREFERENCE = "fastapi-radar-language";

export function preferredLanguage(): Language {
  const stored = readPreference(LANGUAGE_PREFERENCE);
  if (stored === "en" || stored === "zh") return stored;
  return navigator.language.toLowerCase().startsWith("zh") ? "zh" : "en";
}

export const LanguageContext = createContext<Language>("en");

export const useText = (): Text => TEXTS[useContext(LanguageContext)];

// Numbers and times look the same in both languages.

export function formatMs(ms: number): string {
  if (ms >= 60_000) return `${(ms / 60_000).toFixed(1)} min`;
  if (ms >= 1000) return `${(ms / 1000).toFixed(2)} s`;
  return `${ms >= 10 ? Math.round(ms) : ms.toFixed(1)} ms`;
}

const pad = (value: number, length = 2) => String(value).padStart(length, "0");

export function formatTime(moment: string, withMs = false): string {
  const date = new Date(moment);
  const time = [date.getHours(), date.getMinutes(), date.getSeconds()].map((n) => pad(n)).join(":");
  return withMs ? `${time}.${pad(date.getMilliseconds(), 3)}` : time;
}

export function formatDateTime(moment: string): string {
  const date = new Date(moment);
  const day = [date.getFullYear(), pad(date.getMonth() + 1), pad(date.getDate())].join("-");
  return `${day} ${formatTime(moment, true)}`;
}
