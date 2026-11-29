import os, uvicorn
if __name__ == "__main__":
    uvicorn.run("services.agent_policy.app:app", host="0.0.0.0", port=int(os.environ.get("PORT", 8002)))
