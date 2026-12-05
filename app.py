from ollama import chat
from tools import (
    calculator,
    get_weather,
    open_file,
    search_documents,
    run_python,
    query_database,
    internet_search,
    analyze_image
)
from voice import listen, speak

all_tools = [
    calculator,
    get_weather,
    open_file,
    search_documents,
    run_python,
    query_database,
    internet_search,
    analyze_image
]

available_tools = {func.__name__: func for func in all_tools}

memory = [
    {
        "role": "system",
        "content": (
            "You are a local AI agent running directly on the user's Windows computer with full access "
            "to local files, images, documents, Python, and tools. "
            "NEVER say you cannot access local files or images. "
            "When a tool returns output (such as an image description from analyze_image or text from search_documents), "
            "treat that tool output as ground truth and present it directly to the user."
        )
    }
]

mode = input("Choose mode (1 = Text, 2 = Voice): ").strip()

while True:
    if mode == "2":
        question = listen()
        if not question:
            continue
    else:
        question = input("You: ")

    if question.lower() in ["exit", "quit", "stop"]:
        if mode == "2":
            speak("Goodbye!")
        break

    memory.append({"role": "user", "content": question})

    response = chat(
        model="llama3.2",
        messages=memory,
        tools=all_tools
    )

    if response.message.tool_calls:
        memory.append(response.message)

        for tool in response.message.tool_calls:
            func = available_tools.get(tool.function.name)
            if func:
                result = func(**tool.function.arguments)
                print(f"[Tool used: {tool.function.name} -> {str(result)[:120]}...]")

                memory.append({
                    "role": "tool",
                    "content": str(result),
                    "name": tool.function.name
                })

        final_response = chat(model="llama3.2", messages=memory)
        reply = final_response.message.content
    else:
        reply = response.message.content

    if mode == "2":
        speak(reply)
    else:
        print("AI:", reply)

    memory.append({"role": "assistant", "content": reply})