from langchain_core.documents import Document
from langchain_core.tools import BaseTool, tool
from langchain_core.vectorstores import InMemoryVectorStore
from langchain_openai import OpenAIEmbeddings

from agent.observability import observed_span

from langchain.tools import ToolRuntime
from langchain_core.messages import HumanMessage

from agent.RAG.knowledege import KnowledgeBase

def create_project_search(
    documents: list[Document],
    embeddings: OpenAIEmbeddings,) -> BaseTool:
    
    """构建项目资料索引并返回只读检索工具。"""

    store = InMemoryVectorStore(embeddings)
    store.add_documents(documents)

    @tool
    def project_search(query: str) -> list[dict[str, str]]:

        """查询个人网站项目资料，返回相关段落和可引用的出处。"""
        
        with observed_span("rag.retrieve",attributes={"rag.source":"project_kb"}) as span:
            res=store.similarity_search(query,k=3)
            span.set_attribute("rag.hit_count",len(res))
            return [
                {"content": doc.page_content, "source": doc.metadata["source"]}
                for doc in res
            ]

    return project_search

def create_knowledge_search(knowledge:KnowledgeBase,*,model=None)->BaseTool:
    
    """将当前公开资料库接入现有工具注册流程。"""

    @tool
    def project_search(query:str,runtime:ToolRuntime)->list[str]:
        """查询公开资料并返回相关正文。"""
        question=next(
            (msg.text for msg in reversed(runtime.state["messages"]) if isinstance(msg,HumanMessage)),
            query,
        )
        results=knowledge.search(query,question,model=model)
        return [result["content"] for result in results]

    return project_search
