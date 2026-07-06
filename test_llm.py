"""
test_llm.py - 环境测试脚本

用途：
    验证项目环境是否正确配置，特别是 LLM API 调用是否正常。
    在正式开始开发前运行此脚本，确保所有配置无误。

测试内容：
    1. 检查 API Key 是否已配置
    2. 测试 LLM 调用（智谱 GLM 模型）
    3. 测试 Embedding 调用
    4. 检查关键依赖是否安装

使用方法：
    python test_llm.py

预期结果：
    全部测试通过，看到模型返回的问候语和向量维度信息。
"""

import sys


def check_api_key():
    """检查 API Key 是否配置"""
    print("[测试 1/4] 检查 API Key 配置...")
    try:
        import config
        if not config.ZHIPU_API_KEY or config.ZHIPU_API_KEY == "":
            print("[X] 未通过: config.py 中的 ZHIPU_API_KEY 为空！")
            print("   请前往 https://open.bigmodel.cn/usercenter/apikeys 申请 API Key")
            print("   然后将 Key 填入 config.py 的 ZHIPU_API_KEY 变量")
            return False
        # 隐藏部分 Key 显示，保护隐私
        masked_key = config.ZHIPU_API_KEY[:4] + "****" + config.ZHIPU_API_KEY[-4:]
        print(f"[OK] 通过: API Key 已配置 ({masked_key})")
        return True
    except ImportError:
        print("[X] 未通过: 找不到 config.py 文件")
        return False


def check_dependencies():
    """检查关键依赖是否安装"""
    print("\n[测试 2/4] 检查依赖安装...")
    required = {
        "langchain": "LangChain 核心",
        "langchain_community": "LangChain 社区扩展",
        "zhipuai": "智谱 AI SDK",
        "chromadb": "Chroma 向量数据库",
        "pypdf": "PDF 解析",
        "gradio": "Web 界面",
    }

    all_ok = True
    for module, desc in required.items():
        try:
            __import__(module)
            print(f"  [OK] {desc} ({module})")
        except ImportError:
            print(f"  [X] {desc} ({module}) - 未安装")
            all_ok = False

    if not all_ok:
        print("\n[!] 部分依赖缺失，请运行: pip install -r requirements.txt")
    else:
        print("\n[OK] 所有关键依赖已安装")
    return all_ok


def test_llm():
    """测试 LLM 调用"""
    print("\n[测试 3/4] 测试 LLM 调用...")
    try:
        import config
        if not config.ZHIPU_API_KEY:
            print("[SKIP] 跳过: API Key 未配置，无法测试 LLM 调用")
            print("   请先申请 API Key 并填入 config.py")
            return None
        from src.llm import get_llm
        llm = get_llm()
        response = llm.invoke("你好！请用一句话介绍你自己。")
        answer = response.content
        print(f"[OK] 通过: LLM 响应正常")
        print(f"   模型回答: {answer}")
        return True
    except Exception as e:
        print(f"[X] 未通过: LLM 调用失败")
        print(f"   错误信息: {e}")
        return False


def test_embedding():
    """测试 Embedding 调用"""
    print("\n[测试 4/4] 测试 Embedding 调用...")
    try:
        import config
        if not config.ZHIPU_API_KEY:
            print("[SKIP] 跳过: API Key 未配置，无法测试 Embedding 调用")
            print("   请先申请 API Key 并填入 config.py")
            return None
        from src.llm import get_embeddings
        embeddings = get_embeddings()
        vector = embeddings.embed_query("这是一个测试句子")
        print(f"[OK] 通过: Embedding 响应正常")
        print(f"   向量维度: {len(vector)}")
        print(f"   向量前5个值: {[round(x, 4) for x in vector[:5]]}")
        return True
    except Exception as e:
        print(f"[X] 未通过: Embedding 调用失败")
        print(f"   错误信息: {e}")
        return False


if __name__ == "__main__":
    print("=" * 50)
    print("RAG 项目环境测试")
    print("=" * 50)

    results = []
    results.append(("API Key", check_api_key()))
    results.append(("依赖安装", check_dependencies()))
    results.append(("LLM 调用", test_llm()))
    results.append(("Embedding 调用", test_embedding()))

    print("\n" + "=" * 50)
    print("测试结果汇总")
    print("=" * 50)

    for name, passed in results:
        if passed is True:
            status = "[OK] 通过"
        elif passed is None:
            status = "[SKIP] 跳过"
        else:
            status = "[X] 失败"
        print(f"  {status} - {name}")

    all_passed = all(r[1] is not False for r in results)
    print("\n" + "=" * 50)
    if all_passed:
        print("[OK] 环境验证完成！依赖全部就绪。")
        if any(r[1] is None for r in results):
            print("   部分测试因未配置 API Key 已跳过。")
            print("   配置 Key 后重新运行: python test_llm.py")
        else:
            print("   所有测试通过，可以运行: python main.py")
    else:
        print("[!] 部分测试未通过，请根据提示修复后重试")
    print("=" * 50)

    sys.exit(0 if all_passed else 1)
