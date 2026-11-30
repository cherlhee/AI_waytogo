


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