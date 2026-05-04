import { useState } from "react";
import ReactMarkdown from "react-markdown";

type StockResponse = {
  markdown?: string;
};

export default function App() {
  const [code, setCode] = useState("");
  const [md, setMd] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const handleQuery = async () => {
    if (!code.trim() || loading) return;
    setLoading(true);
    setError("");

    try {
      const resp = await fetch("/api/stock-assistant", {
        method: "POST",
        headers: {
          "Content-Type": "application/json"
        },
        body: JSON.stringify({ stockCode: code.trim() })
      });

      if (!resp.ok) {
        const text = await resp.text();
        throw new Error(text || `Request failed with status ${resp.status}`);
      }

      const data = (await resp.json()) as StockResponse;
      setMd(data.markdown || "暂无结果");
    } catch (e) {
      setError(e instanceof Error ? e.message : "请求失败");
      setMd("");
    } finally {
      setLoading(false);
    }
  };

  return (
    <main className="page">
      <section className="card">
        <h1>股票助手</h1>
        <p className="subtitle">输入股票代码，返回分析结果（Markdown 渲染）</p>

        <div className="form">
          <input
            value={code}
            onChange={(e) => setCode(e.target.value)}
            placeholder="例如：600519 / AAPL / TSLA"
            onKeyDown={(e) => {
              if (e.key === "Enter") handleQuery();
            }}
          />
          <button onClick={handleQuery} disabled={loading}>
            {loading ? "查询中..." : "查询"}
          </button>
        </div>

        {error ? <p className="error">{error}</p> : null}

        <article className="markdown">
          {md ? <ReactMarkdown>{md}</ReactMarkdown> : <p>等待查询...</p>}
        </article>
      </section>
    </main>
  );
}
