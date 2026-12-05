import speech_recognition as sr
import pyttsx3

# Initialize offline Text-to-Speech engine
engine = pyttsx3.init()
engine.setProperty("rate", 175)  # Speed of speech

def speak(text: str):
    """Convert AI text response into spoken audio."""
    print("AI:", text)
    engine.say(text)
    engine.runAndWait()

def listen() -> str:
    """Listen through the microphone and convert speech to text."""
    recognizer = sr.Recognizer()
    with sr.Microphone() as source:
        print("\nListening... (speak now)")
        recognizer.adjust_for_ambient_noise(source, duration=0.5)
        audio = recognizer.listen(source)

    try:
        text = recognizer.recognize_google(audio)
        print("You:", text)
        return text
    except sr.UnknownValueError:
        print("Could not understand audio. Please try again.")
        return ""
    except sr.RequestError as e:
        print(f"Speech recognition error: {e}")
        return ""