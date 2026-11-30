
i like to use same headline menu in index.html at other pages

I checked your uploaded index.html. Your navigation menu and its CSS are currently embedded directly inside the HTML file. 

To use **exactly the same header menu on every webpage**, separate the navigation into two common files:

- js/navbar.js — menu structure and links
- css/style.css — menu design, colors and Pretendard font

This way, you only need to modify one file when changing the navigation menu.

## 1. Folder structure

HOMEPAGE/
│
├── index.html
├── company.html
├── products.html
├── research.html
├── contact.html
│
├── css/
│   └── style.css
│
├── js/
│   └── navbar.js
│
├── images/
│
└── technology/
    ├── ai.html
    ├── slam.html
    ├── radar.html
    └── robot.html


Let's continue developing the **jcradar corporate homepage**.

Current website structure:

```
HOMEPAGE/
│
├── index.html
├── company.html
├── products.html
├── research.html
├── contact.html
│
├── css/
│   └── style.css
│
├── js/
│   └── navbar.js
│
├── images/
│
└── technology/
    ├── ai.html
    ├── radar.html
    ├── slam.html
    └── robot.html
```



## 2. Create a dropdown navigation menu

Similar to the Emesent homepage, hovering over **Technology** will display the four technology pages.

```
 HOME    COMPANY    TECHNOLOGY    PRODUCTS    R&D    CONTACT
                         │
                         ├── Artificial Intelligence
                         ├── Radar Technology
                         ├── SLAM Technology
                         └── Autonomous Robotics
```

Add the following HTML to the navigation section of `index.html`.

```
<div class="dropdown">
    <a href="#technology">Technology ▾</a>

    <div class="dropdown-content">
        <a href="technology/ai.html">Artificial Intelligence</a>
        <a href="technology/radar.html">Radar Technology</a>
        <a href="technology/slam.html">SLAM Technology</a>
        <a href="technology/robot.html">Autonomous Robotics</a>
    </div>
</div>
```

Add the following CSS:

```
.dropdown {
    position: relative;
    display: inline-block;
}

.dropdown-content {
    display: none;
    position: absolute;
    background: #101820;
    min-width: 240px;
    z-index: 1000;
}

.dropdown-content a {
    color: white;
    padding: 16px 20px;
    text-decoration: none;
    display: block;
}

.dropdown-content a:hover {
    background: #008CFF;
}

.dropdown:hover .dropdown-content,
.dropdown:focus-within .dropdown-content {
    display: block;
}
```