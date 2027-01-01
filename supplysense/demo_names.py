"""Realistic names for the synthetic distributor. They are made up from generic words: no brands and no real businesses are meant.

Names depend only on the position of a record, so they never change the random numbers of the simulation.
"""
from __future__ import annotations

PRODUCTS = {
    "Staples": """Sona Masoori Rice|Basmati Rice|Toor Dal|Chakki Atta|Moong Dal|Urad Dal|Chana Dal|Groundnut Oil|Sunflower Oil|Sugar|Iodised Salt|
        Idli Rava|Poha|Besan|Masoor Dal|Kabuli Chana|Rajma|Maida|Jaggery Powder|Turmeric Powder|Red Chilli Powder|Coriander Powder|Mustard Seeds|
        Cumin Seeds|Tamarind|Ragi Flour|Jowar Flour|Rice Bran Oil|Brown Rice|Garam Masala""",
    "Snacks": """Masala Potato Chips|Aloo Bhujia|Moong Dal Namkeen|Glucose Biscuits|Butter Murukku|Salted Peanuts|Khara Boondi|Marie Biscuits|
        Masala Instant Noodles|Cream Biscuits|Roasted Chana|Banana Chips|Chekkalu|Ribbon Pakoda|Cashew Cookies|Sev|Coconut Biscuits|Masala Peanuts|
        Peanut Chikki|Corn Puffs|Cheese Nachos|Digestive Biscuits|Rusk|Khakhra|Popcorn|Soan Papdi|Osmania Biscuits|Mixture|Sesame Chikki|Chocolate Wafers""",
    "Beverages": """Assam Tea|Filter Coffee|Mango Drink|Instant Coffee|Lemon Iced Tea|Masala Chai|Green Tea|Rose Sherbet|Orange Squash|Ginger Tea|
        Badam Drink Mix|Coconut Water|Jeera Soda|Nannari Sherbet|Malt Drink|Guava Juice|Lemon Soda|Apple Juice|Cardamom Tea|Litchi Drink|Mixed Fruit Juice|
        Pineapple Juice|Packaged Water|Cola|Lemonade Mix|Energy Drink|Tulsi Tea|Kokum Sherbet|Ginger Ale|Cold Coffee""",
    "Dairy": """Cow Ghee|Salted Butter|Processed Cheese|Milk Powder|UHT Toned Milk|Cheese Slices|Buffalo Ghee|Malai Paneer|Sweet Lassi|Dairy Whitener|
        Condensed Milk|Mozzarella Cheese|Fresh Cream|Unsalted Butter|Masala Buttermilk|Flavoured Milk|Cheese Spread|Shrikhand|Gulab Jamun Tin|Khoya|
        Rasgulla Tin|Badam Milk|Cheese Cubes|Mango Lassi|Basundi|UHT Full Cream Milk|Rabdi|Kesar Milk|Table Butter|Pizza Cheese""",
    "Personal Care": """Sandal Soap|Coconut Hair Oil|Herbal Toothpaste|Neem Soap|Anti-Dandruff Shampoo|Talcum Powder|Aloe Vera Gel|Shaving Cream|
        Toothbrush|Hand Wash|Amla Hair Oil|Daily Face Cream|Body Lotion|Turmeric Face Wash|Petroleum Jelly|Shikakai Shampoo|Rose Water|Hair Conditioner|
        Deodorant|Lip Balm|Baby Powder|Mouthwash|Cold Cream|Henna Powder|Baby Soap|Sanitary Pads|Hair Gel|Almond Hair Oil|Hand Sanitiser|Sunscreen Lotion""",
    "Home Care": """Detergent Powder|Dishwash Bar|Floor Cleaner|Toilet Cleaner|Liquid Detergent|Agarbatti|Dishwash Liquid|Phenyl|Detergent Bar|
        Mosquito Coil|Glass Cleaner|Fabric Softener|Steel Scrubber|Camphor|Naphthalene Balls|Air Freshener|Garbage Bags|Bleaching Powder|Room Spray|
        Mosquito Repellent Refill|Dhoop Sticks|Cotton Wicks|Kitchen Wipes|Fabric Whitener|Sponge Wipes|Soft Broom|Floor Mop|Drain Cleaner|Matchboxes|Lamp Oil""",
    "Electricals": """LED Bulb 9 W|AA Batteries|Extension Board|LED Tube Light|Ceiling Fan Regulator|Rechargeable Torch|AAA Batteries|Modular Switch|
        LED Bulb 12 W|Three-Pin Plug|Power Strip|Night Lamp|Electric Iron|Insulation Tape|Mosquito Racket|Doorbell|Copper Wire Coil|MCB Switch|USB Charger|
        LED Batten 20 W|Emergency Light|Table Fan|Immersion Rod|Bulb Holder|String Lights|Electric Kettle|Wall Socket|Exhaust Fan|Solar Lantern|Travel Adapter""",
}
PRODUCTS = {category: [n.strip() for n in names.split("|")] for category, names in PRODUCTS.items()}
# Later rounds through a list are other variants of the same product
VARIANTS = ["", "Family Pack", "Value Pack", "Premium", "Mini Pack", "Bulk Pack"]

OWNERS = """Sri Balaji|Lakshmi|Sai Krupa|Annapurna|Ganesh|Venkateswara|Padmavathi|Bhavani|Raghavendra|Saraswathi|Hanuman|Durga|Kanaka|Mahalakshmi|
    Srinivasa|Tirumala|Vasavi|Santoshi|Charminar|Golconda|Kakatiya|Deccan|Godavari|Krishna|Musi|New Bharat|Sri Rama|Gayatri|Nandini|Surya""".split("|")
OWNERS = [n.strip() for n in OWNERS]
SHOPS = {"kirana": ["Kirana Store", "General Store", "Provisions"], "supermarket": ["Supermarket", "Super Bazaar", "Mart"],
         "pharmacy_general": ["Medical and General", "Pharmacy", "Health Store"]}
SUPPLIERS = """Godavari Agro Traders|Deccan Foods Supply|Kakatiya Consumer Goods|Charminar Trading|Krishna Dairy Supply|Golconda Home Products|
    Telangana Staples Supply|Musi Beverages Trading|Nizam Electricals Supply|Bhagyanagar Distributors|Satavahana Mills|Pochampally Traders|
    Nallamala Naturals|Manjeera Packaged Foods|Singareni Wholesale""".split("|")
SUPPLIERS = [n.strip() for n in SUPPLIERS]
DRIVERS = """Ramesh|Suresh|Mahesh|Imran|Venkat|Raju|Srinivas|Anil|Yadagiri|Salim|Naresh|Prakash|Kiran|Joseph|Ravi|Shankar|Ashok|Rafiq|Mohan|Vijay""".split("|")
SITES = ["Hub", "Depot", "Warehouse"]


def _round(names: list[str], n: int) -> str:
    """The n-th name, counted from 0. After the last one the list starts again with a number: Hub, ..., Hub 2."""
    again, i = divmod(n, len(names))
    return f"{names[i]} {again + 1}" if again else names[i]


def product(category: str, n: int) -> str:
    """n counts within the category. Any number of products gets different names."""
    names = PRODUCTS.get(category)
    if not names:                                                          # a category added in the configuration
        return f"{category} Item {n + 1}"
    again, i = divmod(n, len(names))
    variant = VARIANTS[again] if again < len(VARIANTS) else f"Pack {again + 1}"
    return f"{names[i]} {variant}".strip()


def shop(segment: str, n: int) -> str:
    """n counts all shops, so an owner's name comes back only after the whole list."""
    kinds = SHOPS.get(segment, ["Store"])
    again, i = divmod(n, len(OWNERS))
    return f"{OWNERS[i]} {kinds[again % len(kinds)]}" + (f" {again // len(kinds) + 1}" if again >= len(kinds) else "")


def supplier(n: int) -> str:
    return _round(SUPPLIERS, n)


def driver(n: int) -> str:
    return _round(DRIVERS, n)


def warehouse(city: str, n: int, cities: int) -> str:
    again, i = divmod(n, cities)
    return f"{city} {SITES[i % len(SITES)]}" + (f" {again + 1}" if again else "")
