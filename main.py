"""SwasthyaVaani backend: FastAPI + SQLite. Symptom intake only - never diagnoses."""
import os, json, re, sqlite3, secrets, hashlib, hmac
from datetime import datetime, timezone, timedelta
from typing import List, Optional, Literal
import httpx
from fastapi import FastAPI, HTTPException, Depends, Header, Query
from fastapi.responses import Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

DB = os.getenv("DB_PATH", "swasthya.db")
KEY = os.getenv("ANTHROPIC_API_KEY")          # never sent to the frontend
MODEL = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")
CONTACT_PHONE = os.getenv("CONTACT_PHONE", "+91 00000 00000")
CONTACT_EMAIL = os.getenv("CONTACT_EMAIL", "")
Lang = Literal["te", "hi", "ta", "kn", "mr", "en"]
LNAME = {"te": "Telugu", "hi": "Hindi", "ta": "Tamil", "kn": "Kannada", "mr": "Marathi", "en": "English"}
ORDER = ["dur", "sev", "other", "worse", "med", "cond"]
LABEL = {"dur": "Duration", "sev": "Severity", "other": "Other symptoms", "worse": "Getting worse", "med": "Already seen a doctor / treated",
         "cond": "Long-term conditions", "reason": "Health concern", "where": "Body part affected", "chills": "Chills / shivering", "phlegm": "Phlegm with cough",
         "loose": "Loose motions / vomiting", "vision": "Blurred vision / light discomfort", "swell": "Swelling / difficulty moving", "rash": "Rash / itch location"}

# Fixed, adaptive-order questions used in demo mode (one at a time).
Q = {
 "greet": {"en": "Namaste! Welcome to SwasthyaVaani. Please tell me how you are feeling today.",
  "hi": "नमस्ते! स्वास्थ्यवाणी में आपका स्वागत है। कृपया बताइए आज आप कैसा महसूस कर रहे हैं।",
  "te": "నమస్తే! స్వాస్థ్యవాణికి స్వాగతం. ఈ రోజు మీకు ఎలా ఉందో చెప్పండి.",
  "ta": "வணக்கம்! ஸ்வாஸ்த்யவாணிக்கு வரவேற்கிறோம். இன்று உங்களுக்கு எப்படி இருக்கிறது என்று சொல்லுங்கள்.",
  "kn": "ನಮಸ್ಕಾರ! ಸ್ವಾಸ್ಥ್ಯವಾಣಿಗೆ ಸ್ವಾಗತ. ಇಂದು ನಿಮಗೆ ಹೇಗನಿಸುತ್ತಿದೆ ಎಂದು ಹೇಳಿ."},
 "dur": {"en": "When did your symptoms begin?", "hi": "ये लक्षण कब शुरू हुए?",
  "te": "ఈ లక్షణాలు ఎప్పుడు మొదలయ్యాయి?", "ta": "இந்த அறிகுறிகள் எப்போது தொடங்கின?",
  "kn": "ಈ ಲಕ್ಷಣಗಳು ಯಾವಾಗ ಶುರುವಾದವು?"},
 "sev": {"en": "How strong is the pain or discomfort: mild, moderate or severe?",
  "hi": "तकलीफ कितनी तेज़ है? कम, मध्यम या ज़्यादा?",
  "te": "నొప్పి లేదా ఇబ్బంది ఎంత ఎక్కువగా ఉంది? తక్కువ, మధ్యస్థం, లేదా ఎక్కువ?",
  "ta": "வலி அல்லது சிரமம் எவ்வளவு அதிகம்? குறைவு, மிதம், அதிகம்?",
  "kn": "ನೋವು ಅಥವಾ ತೊಂದರೆ ಎಷ್ಟು ಇದೆ? ಕಡಿಮೆ, ಮಧ್ಯಮ, ಹೆಚ್ಚು?"},
 "other": {"en": "Are you having any other symptoms?", "hi": "क्या कोई और लक्षण भी हैं?",
  "te": "ఇంకా ఏమైనా లక్షణాలు ఉన్నాయా?", "ta": "வேறு ஏதாவது அறிகுறிகள் உள்ளனவா?",
  "kn": "ಬೇರೆ ಯಾವುದಾದರೂ ಲಕ್ಷಣಗಳಿವೆಯೇ?"},
 "worse": {"en": "Are these symptoms getting worse?", "hi": "क्या ये लक्षण बढ़ रहे हैं?",
  "te": "ఈ లక్షణాలు ఎక్కువ అవుతున్నాయా?", "ta": "இந்த அறிகுறிகள் அதிகரிக்கின்றனவா?",
  "kn": "ಈ ಲಕ್ಷಣಗಳು ಹೆಚ್ಚಾಗುತ್ತಿವೆಯೇ?"},
 "med": {"en": "Have you already received medical attention for this?",
  "hi": "क्या आपने इसके लिए पहले इलाज या सलाह ली है?",
  "te": "దీనికి ఇప్పటికే వైద్య సహాయం తీసుకున్నారా?",
  "ta": "இதற்காக ஏற்கனவே மருத்துவ உதவி பெற்றீர்களா?",
  "kn": "ಇದಕ್ಕಾಗಿ ಈಗಾಗಲೇ ವೈದ್ಯಕೀಯ ಸಹಾಯ ಪಡೆದಿದ್ದೀರಾ?"}}

# Conservative keyword screen for warning signs. NOT clinically reviewed: have a clinician approve before real use.
URG = ["chest pain", "can't breathe", "cannot breathe", "difficulty breathing", "unconscious", "fainted",
       "seizure", "paralysis", "heavy bleeding", "सीने में दर्द", "सांस लेने में", "बेहोश",
       "ఛాతీ నొప్పి", "ఛాతిలో నొప్పి", "ఊపిరి", "స్పృహ", "நெஞ்சு வலி", "மூச்சு", "மயங்கி",
       "ಎದೆ ನೋವು", "ಉಸಿರಾಟ", "ಪ್ರಜ್ಞೆ"]
LEX = {"Headache": ["headache", "सिरदर्द", "తలనొప్పి", "தலைவலி", "ತಲೆನೋವು"],
       "Dizziness": ["dizz", "चक्कर", "తల తిరుగ", "తలతిరుగ", "மயக்கம்", "தலைசுற்று", "ತಲೆಸುತ್ತು"],
       "Fever": ["fever", "बुखार", "జ్వరం", "காய்ச்சல்", "ಜ್ವರ"],
       "Cough": ["cough", "खांसी", "దగ్గు", "இருமல்", "ಕೆಮ್ಮು"],
       "Stomach pain": ["stomach", "पेट दर्द", "కడుపు నొప్పి", "வயிற்று வலி", "ಹೊಟ್ಟೆ ನೋವು"],
       "Vomiting": ["vomit", "उल्टी", "వాంతి", "வாந்தி", "ವಾಂತಿ"],
       "Chest pain": ["chest pain", "सीने में दर्द", "ఛాతీ నొప్పి", "நெஞ்சு வலி", "ಎದೆ ನೋವು"],
       "Breathing difficulty": ["breath", "सांस", "ఊపిరి", "மூச்சு", "ಉಸಿರಾಟ"]}
DUR = re.compile(r"\d|day|week|month|hour|दिन|हफ्त|सप्ताह|महीने|घंटे|రోజు|వారం|నెల|గంట|நாள்|வாரம்|மாதம்|மணி|ದಿನ|ವಾರ|ತಿಂಗಳ|ಗಂಟೆ", re.I)


MR = {"greet": "नमस्कार! स्वास्थ्यवाणीमध्ये आपले स्वागत आहे. आज तुम्हाला कसे वाटत आहे ते सांगा.", "dur": "ही लक्षणे कधीपासून सुरू झाली?",
 "sev": "त्रास किती आहे? कमी, मध्यम की जास्त?", "other": "आणखी काही लक्षणे आहेत का?", "worse": "ही लक्षणे वाढत आहेत का?",
 "med": "यासाठी तुम्ही आधी उपचार किंवा सल्ला घेतला आहे का?"}
for k, v in MR.items(): Q[k]["mr"] = v
Q.update({
 "where": {"en": "Which part of your body is troubling you?", "hi": "आपके शरीर के किस हिस्से में तकलीफ है?", "mr": "तुमच्या शरीराच्या कोणत्या भागात त्रास होत आहे?", "te": "మీ శరీరంలో ఏ భాగంలో ఇబ్బందిగా ఉంది?", "ta": "உடலின் எந்தப் பகுதியில் சிரமம் உள்ளது?", "kn": "ನಿಮ್ಮ ದೇಹದ ಯಾವ ಭಾಗದಲ್ಲಿ ತೊಂದರೆ ಇದೆ?"},
 "chills": {"en": "Do you have chills or shivering?", "hi": "क्या आपको ठंड लग रही है या कंपकंपी हो रही है?", "mr": "तुम्हाला थंडी वाजत आहे का?", "te": "మీకు చలి లేదా వణుకు ఉందా?", "ta": "குளிர் அல்லது நடுக்கம் இருக்கிறதா?", "kn": "ನಿಮಗೆ ಚಳಿ ಅಥವಾ ನಡುಕ ಇದೆಯೇ?"},
 "phlegm": {"en": "Are you coughing up phlegm?", "hi": "क्या खांसी के साथ बलगम आ रहा है?", "mr": "खोकल्यासोबत कफ पडत आहे का?", "te": "దగ్గుతో పాటు కఫం వస్తోందా?", "ta": "இருமலுடன் சளி வருகிறதா?", "kn": "ಕೆಮ್ಮಿನೊಂದಿಗೆ ಕಫ ಬರುತ್ತಿದೆಯೇ?"},
 "loose": {"en": "Do you have loose motions or vomiting?", "hi": "क्या आपको दस्त या उल्टी हो रही है?", "mr": "तुम्हाला जुलाब किंवा उलट्या होत आहेत का?", "te": "మీకు విరేచనాలు లేదా వాంతులు ఉన్నాయా?", "ta": "வயிற்றுப்போக்கு அல்லது வாந்தி இருக்கிறதா?", "kn": "ನಿಮಗೆ ಭೇದಿ ಅಥವಾ ವಾಂತಿ ಇದೆಯೇ?"},
 "vision": {"en": "Do you have blurred vision or discomfort with light?", "hi": "क्या धुंधला दिखता है या रोशनी से तकलीफ होती है?", "mr": "अंधुक दिसते का किंवा प्रकाशाचा त्रास होतो का?", "te": "చూపు మసకగా ఉందా లేదా వెలుతురుతో ఇబ్బందిగా ఉందా?", "ta": "பார்வை மங்கலாக உள்ளதா அல்லது வெளிச்சம் சிரமமாக உள்ளதா?", "kn": "ದೃಷ್ಟಿ ಮಂಜಾಗುತ್ತಿದೆಯೇ ಅಥವಾ ಬೆಳಕಿನಿಂದ ತೊಂದರೆಯೇ?"},
 "swell": {"en": "Is there any swelling, or trouble moving that area?", "hi": "क्या सूजन है या उस हिस्से को हिलाने में दिक्कत है?", "mr": "सूज आहे का किंवा तो भाग हलवण्यास त्रास होतो का?", "te": "వాపు ఉందా లేదా ఆ భాగాన్ని కదపడంలో ఇబ్బంది ఉందా?", "ta": "வீக்கம் உள்ளதா அல்லது அந்தப் பகுதியை அசைக்க சிரமமா?", "kn": "ಊತ ಇದೆಯೇ ಅಥವಾ ಆ ಭಾಗವನ್ನು ಅಲುಗಾಡಿಸಲು ತೊಂದರೆಯೇ?"},
 "rash": {"en": "Where on the body is the rash or itching?", "hi": "दाने या खुजली शरीर के किस हिस्से में है?", "mr": "पुरळ किंवा खाज शरीराच्या कोणत्या भागात आहे?", "te": "దద్దుర్లు లేదా దురద శరీరంలో ఎక్కడ ఉంది?", "ta": "தடிப்பு அல்லது அரிப்பு உடலில் எங்கே உள்ளது?", "kn": "ದದ್ದು ಅಥವಾ ತುರಿಕೆ ದೇಹದ ಎಲ್ಲಿ ಇದೆ?"},
 "cond": {"en": "Do you have any long-term condition, like diabetes or blood pressure?", "hi": "क्या आपको कोई पुरानी बीमारी है, जैसे शुगर या बीपी?", "mr": "तुम्हाला मधुमेह किंवा रक्तदाब यांसारखा जुना आजार आहे का?", "te": "మీకు షుగర్ లేదా బీపీ వంటి దీర్ఘకాలిక సమస్య ఏమైనా ఉందా?", "ta": "சர்க்கரை அல்லது ரத்த அழுத்தம் போன்ற நீண்டகால பிரச்சினை உள்ளதா?", "kn": "ನಿಮಗೆ ಸಕ್ಕರೆ ಅಥವಾ ಬಿಪಿಯಂತಹ ದೀರ್ಘಕಾಲದ ಸಮಸ್ಯೆ ಇದೆಯೇ?"}})
KIND = {"reason": "text", "sev": "sev", "worse": "yn", "med": "yn", "chills": "yn", "phlegm": "yn", "loose": "yn", "vision": "yn", "swell": "yn"}
TOPICS = {"Fever": ["chills"], "Cough": ["phlegm"], "Stomach pain": ["loose"], "Vomiting": ["loose"], "Loose motions": ["loose"],
          "Headache": ["vision"], "Body/joint pain": ["swell"], "Skin problem": ["rash"]}
URG += ["छातीत दुखत", "श्वास घेण्यास", "बेशुद्ध"]
LEX["Body/joint pain"] = ["joint", "body pain", "back pain", "knee pain", "बदन दर्द", "जोड़", "कमर दर्द", "अंगदुखी", "सांधे", "पाठदुखी", "ఒళ్ళు నొప్పి", "కీళ్ల", "నడుము నొప్పి", "உடல் வலி", "மூட்டு", "முதுகு வலி", "ಮೈ ನೋವು", "ಕೀಲು", "ಬೆನ್ನು ನೋವು"]
LEX["Skin problem"] = ["rash", "itch", "खुजली", "दाने", "खाज", "पुरळ", "దద్దుర్", "దురద", "தடிப்பு", "அரிப்பு", "ದದ್ದು", "ತುರಿಕೆ"]
LEX["Loose motions"] = ["loose motion", "diarr", "दस्त", "जुलाब", "విరేచన", "வயிற்றுப்போக்கு", "ಭೇದಿ"]
for _t, _w in {"Headache": ["डोकेदुखी"], "Dizziness": ["चक्कर"], "Fever": ["ताप"], "Cough": ["खोकला"], "Stomach pain": ["पोटदुखी", "पोट दुखत"],
               "Vomiting": ["उलटी", "उलट्या"], "Chest pain": ["छातीत दुखत"], "Breathing difficulty": ["श्वास"]}.items(): LEX[_t] += _w

Q["reason"] = {"en": "Is there any health problem you would like to tell us about today?", "hi": "क्या आज आप किसी स्वास्थ्य समस्या के बारे में बताना चाहेंगे?", "mr": "आज तुम्हाला एखाद्या आरोग्य समस्येबद्दल सांगायचे आहे का?", "te": "ఈ రోజు మీరు చెప్పాలనుకునే ఏదైనా ఆరోగ్య సమస్య ఉందా?", "ta": "இன்று நீங்கள் சொல்ல விரும்பும் ஏதேனும் உடல்நலப் பிரச்சினை உள்ளதா?", "kn": "ಇಂದು ನೀವು ಹೇಳಲು ಬಯಸುವ ಯಾವುದಾದರೂ ಆರೋಗ್ಯ ಸಮಸ್ಯೆ ಇದೆಯೇ?"}
GOOD = re.compile(r"\b(good|fine|well|ok|okay|great)\b|ठीक|अच्छा|चांगले|बरे|బాగున్న|బాగా|நன்றாக|நல்ல|ಚೆನ್ನಾಗಿ", re.I)
NEGATIVE_WELL = re.compile(r"\b(?:not|don't|do not|isn't|am not|aren't|cannot|can't)\s+(?:(?:feel(?:ing)?|doing)\s+)?(?:good|fine|well|healthy|okay)\b|\bfeeling bad\b|ठीक नहीं|अच्छा नहीं|బాగోలేదు|நன்றாக இல்லை|ಚೆನ್ನಾಗಿಲ್ಲ|बरे नाही", re.I)
HEALTH_CONTEXT = re.compile(r"\b(?:health|symptom|sick|ill|pain|hurt|doctor|medical|feeling|feel|unwell|head|body|stomach|chest|breath|fever|cough|rash|medicine|flu|cold|dizzy|nausea)\b|what(?:'s| is) wrong with me|लक्षण|दर्द|तकलीफ|बीमार|स्वास्थ्य|நோய்|வலி|உடல்நலம்|లక్షణం|నొప్పి|ఆరోగ్యం|ನೋವು|ಆರೋಗ್ಯ|लक्षणे|वेदना|आरोग्य", re.I)
QUESTION_OR_UNRELATED = re.compile(r"\?|\b(?:what|who|where|when|why|how|can you|could you|tell me a joke|weather|capital of|president|football|cricket|movie|song|math)\b|हवामान|மழை|வானிலை", re.I)

NO_ISSUE = re.compile(r"\b(no (health )?(problem|issue|complaint|symptom)s?|nothing|none|not sick|healthy|i am good|i'm good|i feel good|i am fine|i'm fine|all good|no thanks|no thank you)\b|నాకు ఏ సమస్య లేదు|సమస్య లేదు|బాగున్నాను|నాకు బాగుంది|எந்த பிரச்சினையும் இல்லை|பிரச்சினை இல்லை|நான் நன்றாக இருக்கிறேன்|कोई समस्या नहीं|कोई तकलीफ नहीं|मैं ठीक हूँ|मुझे कोई समस्या नहीं|काही त्रास नाही|मी ठीक आहे|ನನಗೆ ಯಾವುದೇ ಸಮಸ್ಯೆ ಇಲ್ಲ|ಸಮಸ್ಯೆ ಇಲ್ಲ|ನಾನು ಚೆನ್ನಾಗಿದ್ದೇನೆ", re.I)
FAREWELL = {
 "en": "Okay, take care, stay healthy, and have a great day ahead! 😊",
 "hi": "ठीक है, अपना ख्याल रखें, स्वस्थ रहें और आपका दिन शुभ हो! 😊",
 "te": "సరే, జాగ్రత్తగా ఉండండి, ఆరోగ్యంగా ఉండండి. మీకు మంచి రోజు కావాలి! 😊",
 "ta": "சரி, கவனமாக இருங்கள், ஆரோக்கியமாக இருங்கள். இனிய நாள் வாழ்த்துகள்! 😊",
 "kn": "ಸರಿ, ಜಾಗ್ರತೆ ವಹಿಸಿ, ಆರೋಗ್ಯವಾಗಿರಿ. ನಿಮ್ಮ ದಿನ ಶುಭವಾಗಿರಲಿ! 😊",
 "mr": "ठीक आहे, काळजी घ्या, निरोगी राहा आणि तुमचा दिवस छान जावो! 😊"
}
UNRELATED = {
 "en": "That seems unrelated to a health concern. Please tell me about any health problem you would like help describing.",
 "hi": "यह स्वास्थ्य समस्या से संबंधित नहीं लगता। कृपया बताएं कि आपको किस स्वास्थ्य समस्या के बारे में बताना है।",
 "te": "ఇది ఆరోగ్య సమస్యకు సంబంధించినదిగా లేదు. దయచేసి మీకు ఉన్న ఆరోగ్య సమస్య గురించి చెప్పండి.",
 "ta": "இது உடல்நலப் பிரச்சினையுடன் தொடர்புடையதாகத் தெரியவில்லை. உங்கள் உடல்நலப் பிரச்சினையைப் பற்றி கூறுங்கள்.",
 "kn": "ಇದು ಆರೋಗ್ಯ ಸಮಸ್ಯೆಗೆ ಸಂಬಂಧಿಸಿದಂತೆ ಕಾಣುತ್ತಿಲ್ಲ. ದಯವಿಟ್ಟು ನಿಮ್ಮ ಆರೋಗ್ಯ ಸಮಸ್ಯೆಯ ಬಗ್ಗೆ ತಿಳಿಸಿ.",
 "mr": "हे आरोग्य समस्येशी संबंधित वाटत नाही. कृपया तुमच्या आरोग्य समस्येबद्दल सांगा."
}
RULES = """You are SwasthyaVaani, a multilingual symptom-intake assistant, NOT a doctor.
Ask ONE short, relevant health-intake question at a time in the patient's selected language.
Do not repeat or acknowledge the patient's answer. Do not say 'noted'.
If the patient clearly says they have no health problem and feel well, reply only NO_ISSUE.
If a message is unrelated to health, reply only UNRELATED.
Do not diagnose, prescribe, or claim that the patient is healthy.
Ask only about symptoms, duration, severity, other symptoms, worsening, prior care, and long-term conditions.
If enough information is collected, reply only DONE.
Be respectful, clear, and concise. Never invent patient details.
"""

class Msg(BaseModel):
    role: Literal["assistant", "patient"]
    text: str = ""
    key: Optional[str] = None
    skipped: bool = False

class IntakeReq(BaseModel):
    lang: Lang = "en"
    messages: List[Msg] = Field(default_factory=list)

class SubmitReq(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    phone: str = Field(min_length=10, max_length=20)
    age: int = Field(ge=0, le=120)
    gender: str = Field(min_length=1, max_length=20)
    lang: Lang
    consent: bool
    messages: List[Msg]
    summary: dict

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value):
        digits = re.sub(r"\D", "", value)
        if len(digits) < 10 or len(digits) > 15:
            raise ValueError("A valid contact number with 10 to 15 digits is required")
        return value.strip()

class Login(BaseModel):
    email: str
    password: str

class StatusReq(BaseModel):
    status: Literal["New", "Under Review", "Reviewed", "Referred for Further Assessment"]

class NoteReq(BaseModel):
    text: str = Field(min_length=1, max_length=2000)

app = FastAPI(title="SwasthyaVaani API")
@app.get("/api/config")
def get_config():
    return {
        "phone": CONTACT_PHONE,
        "email": CONTACT_EMAIL
    }
def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def db():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    return c

def hpw(p, salt):
    return hashlib.pbkdf2_hmac("sha256", p.encode(), salt.encode(), 180000).hex()

def is_urgent(text):
    t = text.lower()
    return any(x in t for x in URG)

def syms_of(messages):
    text = " ".join(m.text for m in messages if m.role == "patient").lower()
    return [name for name, words in LEX.items() if any(w in text for w in words)]

def to_llm(messages):
    return "\n".join(("Patient: " if m.role == "patient" else "Assistant: ") + m.text for m in messages)

def llm(system, prompt, max_tokens=300):
    if not KEY:
        raise RuntimeError("AI service is not configured")
    r = httpx.post("https://api.anthropic.com/v1/messages",
        headers={"x-api-key": KEY, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={"model": MODEL, "max_tokens": max_tokens, "system": system,
              "messages": [{"role": "user", "content": prompt}]}, timeout=35)
    r.raise_for_status()
    return "".join(x.get("text", "") for x in r.json().get("content", []) if x.get("type") == "text").strip()

def build_summary(messages):
    patients = [m.text for m in messages if m.role == "patient" and m.text.strip()]
    text = " ".join(patients)
    syms = syms_of(messages)
    answers = {}
    for i, m in enumerate(messages):
        if m.role == "assistant" and m.key:
            nxt = next((x for x in messages[i + 1:] if x.role == "patient"), None)
            if nxt and not nxt.skipped:
                answers[m.key] = nxt.text
    return {
        "main_symptoms": syms,
        "original_complaint": patients[0] if patients else "",
        "duration": answers.get("dur"),
        "severity": answers.get("sev"),
        "additional": answers.get("other"),
        "worsening": answers.get("worse"),
        "prior_care": answers.get("med"),
        "medical_history": answers.get("cond"),
        "details": [{"label": LABEL.get(k, k), "value": v} for k, v in answers.items()],
        "missing": [LABEL[k] for k in ORDER if k not in answers],
        "narrative": "Patient reports: " + (text or "No details provided.") + ". All details are patient-reported and require review by a qualified healthcare professional.",
        "urgent": any(is_urgent(m.text) for m in messages if m.role == "patient")
    }

MAXQ = 8

@app.post("/api/intake")
def intake(r: IntakeReq):
    patients = [m for m in r.messages if m.role == "patient" and m.text.strip()]
    latest = patients[-1].text.strip() if patients else ""
    asked = {m.key for m in r.messages if m.role == "assistant" and m.key}
    urgent = any(is_urgent(m.text) for m in r.messages if m.role == "patient")

    if not latest:
        return {"question": Q["greet"][r.lang], "key": "greet", "kind": "text", "done": False, "urgent": False, "mode": "demo"}

    latest_symptoms = syms_of([patients[-1]])
    all_symptoms = syms_of(r.messages)

    if not all_symptoms and not NEGATIVE_WELL.search(latest) and (NO_ISSUE.search(latest) or (GOOD.search(latest) and not latest_symptoms)):
        return {"done": True, "no_issue": True, "farewell": FAREWELL[r.lang], "urgent": urgent, "mode": "demo"}

    if QUESTION_OR_UNRELATED.search(latest) and not HEALTH_CONTEXT.search(latest):
        return {"question": UNRELATED[r.lang], "key": "reason", "kind": "text", "done": False, "urgent": urgent, "unrelated": True}

    if not all_symptoms:
        if "reason" not in asked:
            return {"question": Q["reason"][r.lang], "key": "reason", "kind": "text", "done": False, "urgent": urgent, "unrelated": False}

    seq = []
    for symptom in all_symptoms:
        for key in TOPICS.get(symptom, []):
            if key not in seq:
                seq.append(key)
    for key in ORDER:
        if key == "dur" and DUR.search(" ".join(m.text for m in patients)):
            continue
        if key not in seq:
            seq.append(key)

    next_key = next((key for key in seq if key not in asked), None)
    if not next_key or len(asked) >= MAXQ:
        return {"question": None, "done": True, "urgent": urgent, "mode": "demo"}
    return {"question": Q[next_key][r.lang], "key": next_key, "kind": KIND.get(next_key, "text"), "done": False, "urgent": urgent, "mode": "demo"}
@app.post("/api/summary")
def summary(r: IntakeReq):
    s = build_summary(r.messages)
    if KEY:
        try:
            j = json.loads(re.sub(r"```json|```", "", llm(RULES + "Return ONLY JSON with keys main_symptoms (list), duration, severity, additional, worsening, prior_care, medical_history, narrative. Write in English, use only what the patient said, null if unknown.", to_llm(r.messages), 700)))
            s.update({k: j[k] for k in ("main_symptoms", "duration", "severity", "additional", "worsening", "prior_care", "medical_history", "narrative") if k in j})
            s["mode"] = "ai-organized"
        except Exception:
            pass
    return s

@app.post("/api/submit")
def submit(r: SubmitReq):
    if not r.consent: raise HTTPException(400, "Consent is required")
    if len(json.dumps(r.summary)) > 20000: raise HTTPException(400, "Summary too large")
    r.summary["urgent"] = bool(r.summary.get("urgent")) or any(is_urgent(m.text) for m in r.messages if m.role == "patient")
    return {"reference": save(r)}

def save(r, status="New", created=None):
    ref = "SV-" + datetime.now().strftime("%y%m%d") + "-" + secrets.token_hex(2).upper()
    c = db()
    c.execute("insert into submissions(ref,name,phone,age,gender,lang,status,urgent,summary,messages,created) values(?,?,?,?,?,?,?,?,?,?,?)",
              (ref, r.name, r.phone, r.age, r.gender, r.lang, status, int(r.summary["urgent"]),
               json.dumps(r.summary, ensure_ascii=False), json.dumps([m.model_dump() for m in r.messages], ensure_ascii=False), created or now()))
    c.commit(); c.close(); return ref

def worker(authorization: str = Header(None)):
    if not authorization or not authorization.startswith("Bearer "): raise HTTPException(401, "Login required")
    c = db()
    r = c.execute("select w.id,w.name from sessions s join workers w on w.id=s.worker_id where token=? and expires>?", (authorization[7:], now())).fetchone()
    c.close()
    if not r: raise HTTPException(401, "Session expired. Please log in again.")
    return dict(r)

@app.post("/api/login")
def login(r: Login):
    c = db(); w = c.execute("select * from workers where email=?", (r.email.lower(),)).fetchone()
    if not w or not hmac.compare_digest(hpw(r.password, w["salt"]), w["pw_hash"]):
        c.close(); raise HTTPException(401, "Wrong email or password")
    tok = secrets.token_urlsafe(32)
    c.execute("insert into sessions values(?,?,?)", (tok, w["id"], (datetime.now(timezone.utc) + timedelta(hours=8)).isoformat(timespec="seconds")))
    c.commit(); c.close(); return {"token": tok, "name": w["name"]}

@app.get("/api/stats")
def stats(w=Depends(worker)):
    c = db(); q = lambda s: c.execute(s).fetchone()[0]
    d = {"total": q("select count(*) from submissions"), "new": q("select count(*) from submissions where status='New'"),
         "awaiting": q("select count(*) from submissions where status in ('New','Under Review')"),
         "urgent": q("select count(*) from submissions where urgent=1 and status!='Reviewed'")}
    c.close(); return d

def row(r):
    s = json.loads(r["summary"])
    return {"id": r["id"], "ref": r["ref"], "name": r["name"] or "Anonymous", "phone": r["phone"] if "phone" in r.keys() else "", "age": r["age"], "lang": r["lang"], "status": r["status"],
            "urgent": bool(r["urgent"]), "symptoms": ", ".join(s.get("main_symptoms") or []) or (s.get("original_complaint") or "")[:60],
            "duration": s.get("duration"), "created": r["created"]}

@app.get("/api/submissions")
def listing(q: str = "", status: str = "", w=Depends(worker)):
    c = db(); rows = c.execute("select * from submissions order by urgent desc, created desc").fetchall(); c.close()
    out = [row(r) for r in rows]
    if q: out = [o for o in out if q.lower() in json.dumps(o, ensure_ascii=False).lower()]
    if status: out = [o for o in out if o["status"] == status]
    return out

@app.get("/api/submissions/{sid}")
def detail(sid: int, w=Depends(worker)):
    c = db(); r = c.execute("select * from submissions where id=?", (sid,)).fetchone()
    if not r: c.close(); raise HTTPException(404, "Not found")
    notes = [dict(n) for n in c.execute("select n.text,n.created,w.name from notes n join workers w on w.id=n.worker_id where submission_id=? order by n.id", (sid,))]
    c.close()
    return {**row(r), "phone": r["phone"], "gender": r["gender"], "summary": json.loads(r["summary"]), "messages": json.loads(r["messages"]), "notes": notes}

@app.patch("/api/submissions/{sid}/status")
def set_status(sid: int, r: StatusReq, w=Depends(worker)):
    c = db(); c.execute("update submissions set status=? where id=?", (r.status, sid)); c.commit(); c.close(); return {"ok": True}

@app.post("/api/submissions/{sid}/notes")
def add_note(sid: int, r: NoteReq, w=Depends(worker)):
    c = db(); c.execute("insert into notes(submission_id,worker_id,text,created) values(?,?,?,?)", (sid, w["id"], r.text, now())); c.commit(); c.close(); return {"ok": True}

SEED = [("Lakshmi", 62, "F", "te", "Under Review", ["నాకు మూడు రోజులుగా తలనొప్పి మరియు తల తిరుగుడు ఉంది.", "", "మధ్యస్థం", "కొంచెం వాంతి", "లేదు", "లేదు"]),
 ("Ramesh", 58, "M", "hi", "New", ["मुझे दो दिन से बुखार और खांसी है।", "", "ज़्यादा", "बदन दर्द", "हाँ, बढ़ रहा है", "नहीं"]),
 ("Meenakshi", 70, "F", "ta", "New", ["எனக்கு நெஞ்சு வலி இருக்கிறது, மூச்சு விட சிரமம்.", "இன்று காலை முதல்", "அதிகம்", "வியர்வை", "ஆம்", "இல்லை"]),
 ("Suresh", 45, "M", "kn", "Reviewed", ["ನನಗೆ ಒಂದು ವಾರದಿಂದ ಹೊಟ್ಟೆ ನೋವು ಇದೆ.", "", "ಮಧ್ಯಮ", "ವಾಂತಿ", "ಇಲ್ಲ", "ಇಲ್ಲ"]),
 (None, 34, "F", "en", "Referred for Further Assessment", ["I have had a cough and fever for five days.", "", "moderate", "tiredness", "no, same", "I visited a pharmacy"])]

@app.on_event("startup")
def init():
    c = db()
    c.executescript("""create table if not exists workers(id integer primary key,email text unique,name text,pw_hash text,salt text);
    create table if not exists sessions(token text primary key,worker_id int,expires text);
    create table if not exists submissions(id integer primary key,ref text unique,name text,age int,gender text,lang text,status text,urgent int,summary text,messages text,created text);
    create table if not exists notes(id integer primary key,submission_id int,worker_id int,text text,created text);""")
    # Backward-compatible migration for databases created before contact numbers were added.
    columns = [x["name"] for x in c.execute("pragma table_info(submissions)").fetchall()]
    if "phone" not in columns:
        c.execute("alter table submissions add column phone text not null default ''")
    if not c.execute("select 1 from workers").fetchone():
        salt = secrets.token_hex(8)
        c.execute("insert into workers(email,name,pw_hash,salt) values(?,?,?,?)", (os.getenv("DEMO_EMAIL", "worker@swasthya.demo"), "Demo Health Worker", hpw(os.getenv("DEMO_PASSWORD", "Demo@1234"), salt), salt))
    seed = not c.execute("select 1 from submissions").fetchone()
    c.commit(); c.close()
    if seed:  # fictional demo patients
        for i, (n, a, g, l, st, ans) in enumerate(SEED):
            ms = [Msg(role="assistant", text=Q["greet"][l], key="greet"), Msg(role="patient", text=ans[0])]
            for k, t in zip(ORDER, ans[1:]):
                if k == "dur" and not t: continue
                ms += [Msg(role="assistant", text=Q[k][l], key=k), Msg(role="patient", text=t)]
            s = build_summary(ms); s["mode"] = "demo-sample (fictional)"
            save(SubmitReq(name=n or "Anonymous", phone="+910000000000", age=a, gender=g, lang=l, consent=True, messages=ms, summary=s), st, (datetime.now(timezone.utc) - timedelta(hours=i * 5)).isoformat(timespec="seconds"))

@app.get("/")
def index(): return FileResponse(os.path.join(os.path.dirname(__file__), "static", "index.html"))

@app.get("/api/tts")
def tts(lang: Lang, q: str = Query(..., min_length=1, max_length=200)):
    """Fallback voice for languages the device has no speech voice for (needs internet on the server)."""
    try:
        r = httpx.get("https://translate.google.com/translate_tts", params={"ie": "UTF-8", "client": "tw-ob", "tl": lang, "q": q},
                      headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
        r.raise_for_status()
    except Exception:
        raise HTTPException(502, "Voice service unavailable")
    return Response(r.content, media_type="audio/mpeg")

app.mount("/static", StaticFiles(directory=os.path.join(os.path.dirname(__file__), "static")), name="static")