"""示例：非 AETHER kernel 的外部 Agent 通过 GovernanceSDK 调用治理能力。

运行: python examples/guard_external_agent.py
"""
from ether_ai.governance.contracts import Decision
from ether_ai.governance.sdk import GovernanceSDK


def main():
    sdk = GovernanceSDK()
    print("capabilities:", sdk.capabilities())

    decision = sdk.guard_before(
        actor_id="external-agent",
        tool="file_write",
        params={"path": "/etc/passwd", "content": "x"},
    )
    print("file_write /etc/passwd ->", decision)

    if decision == Decision.ALLOW:
        sdk.guard_after("external-agent", "file_write", "written")
    else:
        print("被治理层拦截，未执行")

    ok, msg = sdk.verify_chain()
    print("audit:", ok, msg)


if __name__ == "__main__":
    main()
