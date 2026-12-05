from ollama import chat

memory = []

while True:
    question = input("You: ")
    if question.lower() == "exit":
        break

    # Save your message to memory
    memory.append({"role": "user", "content": question})

    # Send the full conversation history to Ollama
    response = chat(model="llama3.2", messages=memory)
    reply = response.message.content

    print("AI:", reply)

    # Save the AI's reply to memory
    memory.append({"role": "assistant", "content": reply})

