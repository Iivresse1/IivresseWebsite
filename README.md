# IivresseWebsite
我的个人网站主要包含了我编写的助手agent，可以通过rag检索的MQE，HyDE查询知识库资料，可以储存用户对话内容，并将对话持久化。agent可以创建多个会话，可以设置归档状态。不同端的新建会话会在云端同步，移动端也能看到PC端创建的会话以及会话内容。

怎么创建的这个agent呢？从架构开始。我决定采用Langchain和Langgraph框架来构建agent，同时构建一个业务和接口，核心架构，工具，数据库相互隔离的模块化的目录结构来存储源码。整体目录如下：

```text
webwrapper/
├── frontend/
│   ├── index.html
│   ├── css/
│   ├── js/
│   └── assets/
└── introduceAI/
    └── src/
        └── introduceAI/
            ├── agent/
            │   ├── core/
            │   │   ├── llm.py
            │   │   ├── react.py
            │   │   ├── supervisor.py
            │   │   ├── tool_registry.py
            │   │   └── verifier.py
            │   ├── graph/
            │   │   └── workflow.py
            │   ├── memory/
            │   │   └── memory.py
            │   ├── prompt/
            │   │   └── prompt.py
            │   ├── RAG/
            │   │   └── knowledege.py
            │   ├── free_model_pool.py
            │   ├── observability.py
            │   └── rag_sync_span_processor.py
            ├── service/
            │   ├── auth/
            │   ├── todo/
            │   ├── assistant_settings.py
            │   ├── controller.py
            │   └── demo.py
            ├── tools/
            ├── protocols/
            │   └── MCP.py
            ├── knowledge/  （默认资料目录）
            ├── data/       （运行时数据库目录）
            ├── pyproject.toml
            └── uv.lock
```




	agent是存放整体agent流的核心目录，包含core核心目录，存放langgraph的图文件目录，agent记忆功能的目录，存放各阶段输入的system提示词的目录，以及存放RAG知识库的目录。在所有子目录外，再独立写免费模型池，agent循环trace监测的py文件。然后项目当前也预留了MCP协议的目录还未实装MCP功能。后面则是业务目录service，包含计划待办，用户注册登录验证的业务实现。关于远程工作的模块目前还未实现。我的预设计是通过连接远程SSH接通本地codex，并将本地的会话同步在云端可见，云端输入并在本地进行工作。使用了相对路径读frontend，frontend和最外层的introduceAI目录并列即可读取。


## 1.llm.py

创建了两个类，一个类是创建接免费池的模型，一个类是默认的读取并创建自定义配置的OPENAI的模型。逻辑:如果未设置自定义模型，则优先读取免费池模型 ，否则优先读取自定义模型。这个在前端可以自己设置。模型的联网检索通过Tavily实现，可以自定义接入Tavily的apikey，如果你想也可以用serpapi，seedata等等其他的。我已经批量提供了一些tavily apikey供使用体验。

## 2.react.py

配置了一个提取网页标题和地址的函数用于输出的时候可以附带。React主类初始化用了Langchain的wrap_model_call中间件包裹追踪类，run主函数默认传入任务清单，可传验收的feedback（验收失败轮次自动带回，做一个if判断）。所有的AIMessage都先并入candidate候选回复，交给verify的节点提取正式的reply。流式输出在循环里已经实现。run函数返回LoopResult类，与工具联动时ReactContext作为内容的schema格式。

## 3.supervisor.py

Supervisor决定任务由谁执行，并分发指定的任务清单。TODO_LISTS类默认携带三种子agent的原提示词，tuple元组存储。supervisor主类初始化用with_structered_output的functional_calling方式调用Dispatch类结构化输出。主类的dispatch函数则实现决定执行者和分发清单的功能，同时如果验收失败传回了review_feedback，做一个if判断，也加入清单。

## 4.tool_registry.py

按名称注册工具，同时配备筛选工具类，返回可用工具的功能函数。

## 5.verifier.py

Judge类为传递的state参数类。主类Verifier的verify函数向模型传入会话messages和todolist以及工具结果，进行复核判断结果是否满足了原始需求。

## 6.workflow.py

LnagGraph的节点流程图。具体图流程如下：

```mermaid
flowchart TD
    S([START]) --> T["start_turn · 初始化并派发"]
    T -->|直接回复| A["simple · 生成回复"]
    T -->|通用执行| P["primary · 执行任务"]
    T -->|资料查询| R["research · 检索并生成候选回复"]

    A --> E([END])
    P --> V{"verify · 处理候选回复"}
    R --> V

    V -->|通过或按只读网页查询直接返回| M["process_memory · 处理本轮记忆"]
    V -->|需要重试| D["dispatch · 带反馈重新派发"]
    V -->|结束本轮| E
    M --> E

    D --> A
    D --> P
    D --> R
```



## 7.knowledge.py

知识库同步和 RAG 检索。后台会定期扫描资料目录，把新增或修改的文件转换成文本，切分后更新向量索引。查询时先用 MQE，让模型把搜索词扩展成两条互补的问法，再和原始问题一起检索。如果原始问题和整库摘要的相似度达到阈值，还会用 HyDE 生成一段假设正文，作为额外的搜索线索。最后把几路检索结果按排名合并，取前三个实际资料片段交给 Agent。

## 8.observability和rag_sync_span_processor

所有的agent流程的单一轮次是一个trace，一个具体操作是一个span，工具执行和知识库检索各自用 span 记录，两个py将这些span全部用observed_span包裹起来，模型调用、工具执行和知识库检索各自用 span 记录。不过因为LangSmith额度限制，所以RagSyncSpanProcessor先暂存本次同步的 span，等整轮结束后，只有失败时才把整条 trace 送进导出队列。
## 9.service下的auth

做账号验证，邮件发送验证，绑定邮箱，route.py则揽括了所有的可能状况，并写好了路由。

## 10.todo

是计划待办模块的具体实现

## 11.controller.py

agent助手的后端接口。服务启动时，会把模型、搜索工具、知识库和会话存储组装起来。收到聊天请求后，先根据登录账号找到对应的会话，再读取历史和已保存的偏好，交给 LangGraph 执行。前端通过 NDJSON 流接收正文和工具事件，所以在助手还没答完时，就可以展开查看它用了什么工具、搜了什么词、找到了哪些网页。会话列表、归档和删除也由这里提供接口。

## 12.demo.py

demo就是串起前端静态页面的py文件。这个文件把 FastAPI 后端和前端静态页面接在一起。它导入 controller.py 里的应用，再把外层的 frontend 目录挂到网站根路径。按本地目录结构把两者放好后，启动该入口就能打开页面并调用后端接口。

## 13.工具目录

包含文件读写，文件路径检索，文本内容检索，持久化笔记，知识库搜索，网页搜索工具。

## 14.项目依赖使用uv装配，pyproject.toml内有完整的依赖目录，环境。




