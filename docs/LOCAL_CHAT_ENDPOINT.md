# Moving local models to Orchestration

Gateway uses Orchestration for local inference. Register the GGUF on the
inference host in [Orchestration](https://github.com/bigbertharig/llm_orchestration/blob/main/docs/STANDALONE.md)
and [connect the controller to Gateway](GETTING_STARTED.md#connect-local-models).
Then select its model profile in a new Chat or Coding conversation.
Existing conversations are still readable.
