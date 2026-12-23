# আর্ট কিট: Nano Banana (Gemini অ্যাপ) প্রম্পট

প্রথম গল্প "দাদির সিন্দুক"-এর জন্য মোট ছবি: ব্যাকগ্রাউন্ড ৬টি, জিনিস ৭টি, চরিত্র ১৫টি।
সব ছবি Telegram বটে **Attach → File** হিসেবে পাঠান (Photo হিসেবে পাঠালে মান কমে যায়)। ক্যাপশনের নাম হুবহু মিলতে হবে।

## ধাপ ০: স্টাইল ঠিক করা (একবার)
Gemini অ্যাপে প্রথম ছবিটা বানিয়ে পছন্দ হলে, বাকি সব ছবি একই চ্যাটে বানান এবং আগের ছবি জুড়ে বলুন
"একই স্টাইলে" / "একই চরিত্র, শুধু অভিব্যক্তি বদলাও"। তাহলে স্টাইল ও চরিত্র এক থাকবে।

**সব প্রম্পটের শুরুতে বসবে (স্টাইল লাইন):**
> Flat 2D vector cartoon illustration, Bangladeshi village setting, simple shapes, big round head, small dot eyes, clean thin outlines, soft warm colors, no gradients, no shadows, no text, no watermark.

## ক) ব্যাকগ্রাউন্ড (৬টি, লম্বা ৯:১৬)
সব ব্যাকগ্রাউন্ডে "কোনো মানুষ নেই", আর নিচের ৩৫% জায়গা ফাঁকা মাটি/মেঝে (সেখানে চরিত্র দাঁড়াবে)।

| ক্যাপশন | প্রম্পট (স্টাইল লাইনের পরে) |
|---|---|
| `bg village_road_day` | Vertical 9:16. A Bangladeshi village road and bus stop in daytime, a tea stall with a tin roof, banana and coconut trees, blue sky, empty dirt road in the lower third. No people. |
| `bg yard_day` | Vertical 9:16. A village courtyard (uthan) in daytime, a mud house with a thatched roof in the middle, vegetable garden fence, a papaya tree, empty ground in the lower third. No people. |
| `bg house_inside_day` | Vertical 9:16. Inside a simple village mud house in daytime, light coming through a window, shelves with clay jars on the wall, a wooden bed on the left, plain floor in the lower third. No people. |
| `bg house_inside_night` | Vertical 9:16. Same village house interior at night, dark blue room, warm lantern glow, plain floor in the lower third. No people. |
| `bg pond_dusk` | Vertical 9:16. A village pond ghat (steps to the water) at sunset, orange sky, coconut palms reflected in the water, empty grass in the lower third. No people. |
| `bg yard_night` | (ঐচ্ছিক, পরের গল্পের জন্য) Vertical 9:16. The village courtyard at night, moonlight, lantern on a post, empty ground in the lower third. No people. |

## খ) জিনিসপত্র (৭টি) — সাদা/হালকা ধূসর সমান ব্যাকগ্রাউন্ডে
প্রম্পটের শেষে যোগ করুন: "on a plain solid light gray background, centered, nothing else, no shadow on the background".

| ক্যাপশন | প্রম্পট |
|---|---|
| `prop bus` | side view of an old colorful Bangladeshi passenger bus, red and yellow |
| `prop trunk` | an old closed black metal trunk (sindhuk) with a rusty padlock, three-quarter view |
| `prop trunk_open` | the same old metal trunk, lid open, inside bundles of cash wrapped in white cloth and one small notebook |
| `prop lantern` | an old hurricane kerosene lantern glowing warm yellow |
| `prop hen` | a brown village hen, side view |
| `prop notebook` | a small worn school exercise notebook with a rubber band |
| `prop shop` | a small village grocery shop front with a tin roof and an empty blank signboard (no text) |

## গ) চরিত্র (১৫টি) — সমান হালকা ধূসর ব্যাকগ্রাউন্ডে, পুরো শরীর, সামনে বা সামান্য পাশ ফিরে
প্রম্পটের শেষে: "full body standing, plain solid light gray background, no shadow on the background, arms relaxed".
প্রথমে প্রতিটি চরিত্রের `neutral` বানান, তারপর সেই ছবি জুড়ে: "same character, same clothes, only change the face to happy" ইত্যাদি।

| চরিত্র | বর্ণনা | ছবি ও ক্যাপশন |
|---|---|---|
| দাদি `dadi` | elderly Bangladeshi village woman, gray hair in a bun, white sari with a thin border, kind wrinkled face, small gold-rimmed glasses | `char dadi neutral`, `char dadi happy`, `char dadi sad`, `char dadi angry` |
| রহিম `rahim` | Bangladeshi man about 35, tired look, checked shirt and dark trousers, carrying nothing | `char rahim neutral`, `char rahim happy`, `char rahim sad`, `char rahim surprised` |
| মিনু `minu` | 8-year-old girl, two ponytails with red ribbons, yellow frock, cheerful | `char minu neutral`, `char minu happy`, `char minu surprised` |
| জরিনা খালা `jorina` | middle-aged village woman, bright green sari, gossipy expression, hand near mouth in surprised pose | `char jorina neutral`, `char jorina happy`, `char jorina surprised`, `char jorina sad` |

ইমোশন মানে: neutral = শান্ত, happy = হাসি, sad = মন খারাপ, angry = রাগ, surprised = অবাক।

## লোগো (ঐচ্ছিক, পরে)
গোল বা চারকোণা লোগো সমান ব্যাকগ্রাউন্ডে বানিয়ে ক্যাপশন `logo` দিয়ে পাঠান। না দিলে নামের লেখা-ব্যাজ বসবে।

## যাচাই
সব ছবি পাঠানো হলে বট প্রতিটির নিশ্চয়তা দেবে। তারপর `/preview` দিন; সরল আঁকা ছবি আসল ছবিতে বদলে ভিডিও বানাবে।
কোনো ছবি না থাকলে সেই জায়গায় সরল আঁকা ছবি বসে, তাই অর্ধেক পাঠালেও ভিডিও বানানো যায়।
