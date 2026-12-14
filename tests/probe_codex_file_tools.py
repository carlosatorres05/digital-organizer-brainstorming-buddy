"""Official CLI handshake/schema acceptance only: never starts a model turn or reads auth files."""
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from workbench.codex_client import JsonRpcProcess, CodexClient, disabled_features, ELF_INSTRUCTIONS
from workbench.local_files import TOOLS


def main():
    with TemporaryDirectory(prefix="dobby-codex-handshake-",dir=Path(__file__).parent) as folder:
        root=Path(folder).resolve()
        with JsonRpcProcess(root,file_tools=True,timeout=40) as rpc:
            CodexClient(root)._initialize(rpc)
            effective=rpc.call("config/read",{"includeLayers":False,"cwd":str(root)})["config"]
            assert effective.get("features",{}).get("hooks") is False
            config={"mcp_servers":{name:{"enabled":False} for name in effective.get("mcp_servers",{})},
                    "features":{key:False for key in disabled_features(file_tools=True)},
                    "web_search":"disabled","project_doc_max_bytes":0,"notify":[],"developer_instructions":"","instructions":""}
            del effective
            result=rpc.call("thread/start",{"model":"gpt-6.1-sol","modelProvider":"openai","allowProviderModelFallback":False,
                "cwd":str(root),"approvalPolicy":"never","sandbox":"read-only","environments":[],"runtimeWorkspaceRoots":[],
                "dynamicTools":TOOLS,"ephemeral":True,"baseInstructions":ELF_INSTRUCTIONS,"developerInstructions":ELF_INSTRUCTIONS,"config":config})
            assert result.get("sandbox",{}).get("type")=="readOnly" and result.get("approvalPolicy")=="never"
            assert not result.get("instructionSources")
            print("CLI oficial: conexión y seis herramientas aceptadas; sandbox de solo lectura; sin turno ni consulta a modelo.")


if __name__=="__main__":main()
